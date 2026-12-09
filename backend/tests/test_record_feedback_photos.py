from io import BytesIO

import pytest


def test_scope_feedback_search_and_revisions(database_app, upload):
    client = database_app.test_client()
    client.post("/api/records", json=upload)
    key = upload["record_id"]
    url = f"/api/records/{key}/label"
    feedback = {"outside_scope": True, "revision": 1, "corrected_at": upload["captured_at"]}
    assert client.patch(url, json=feedback).json["record"]["outside_scope"]
    assert client.patch(url, json=feedback).json["updated"] is False
    legacy = {"corrected_label": "other", "revision": 1, "corrected_at": upload["captured_at"]}
    assert client.patch(url, json=legacy).json["updated"] is False
    query = {"record_id": key[:8].upper()}
    assert client.get("/api/records", query_string=query).json["records"][0]["predicted_id"] == 0
    stats = client.get("/api/stats", query_string=query).json
    assert stats["outside_scope_count"] == 1
    assert stats["other_count"] == 1
    assert sum(c["effective_count"] for c in stats["categories"]) == 0
    assert client.get("/api/records", query_string={"category_id": "other", "category_basis": "effective"}).json["total"] == 1
    correction = dict(corrected_id=2, revision=2, corrected_at=upload["captured_at"])
    assert not client.patch(url, json=correction).json["record"]["outside_scope"]
    assert client.patch(url, json=feedback).status_code == 409
    assert client.get("/api/records?record_id=%25").status_code == 400


def test_private_photo_roundtrip(database_app, upload):
    image = pytest.importorskip("PIL.Image")
    class Bucket:
        def __init__(self):
            self.objects = {}
            self.available = False

        def put_object(self, Bucket, Key, Body, ContentType):
            if not self.available:
                raise OSError("unavailable")
            self.objects[Key] = Body

        def get_object(self, Bucket, Key):
            return {"Body": BytesIO(self.objects[Key])}

    def jpeg(color):
        buffer = BytesIO()
        image.new("RGB", (20, 20), color).save(buffer, "JPEG")
        return buffer.getvalue()

    bucket = Bucket()
    database_app.extensions["record_photo_storage"] = bucket
    database_app.config["API_TOKEN"] = "fixture"
    client = database_app.test_client()
    headers = {"Authorization": "Bearer fixture"}
    client.post("/api/records", json=upload, headers=headers)
    url = "/api/records/" + upload["record_id"] + "/photo"
    def put(data):
        return client.put(url, headers=headers, data=data, content_type="image/jpeg")
    assert client.get(url).status_code == 401
    assert client.get(url, headers=headers).status_code == 404
    assert put(b"broken").status_code == 400
    photo = jpeg("green")
    assert put(photo).status_code == 503
    assert not client.get("/api/records", headers=headers).json["records"][0]["has_photo"]
    bucket.available = True
    assert put(photo).status_code == 201
    assert put(photo).status_code == 200
    assert put(jpeg("red")).status_code == 409
    assert len(bucket.objects) == 1
    response = client.get(url, headers=headers)
    assert response.status_code == 200 and response.mimetype == "image/jpeg"
    assert response.data == next(iter(bucket.objects.values()))
    assert client.get("/api/records", headers=headers).json["records"][0]["has_photo"]
