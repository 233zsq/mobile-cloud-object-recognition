"""Authenticated record photos stored in a private R2 bucket."""

from contextlib import closing
from hashlib import sha256
from io import BytesIO
import re
from uuid import UUID

from flask import Response, current_app, request
from sqlalchemy import update

from . import api
from ..errors import ApiError
from ..extensions import db
from ..models import InferenceRecord
from ..services.records import UUID_PATTERN

MAX_BYTES = 8 * 1024 * 1024


def storage():
    config = current_app.config
    if not config["API_TOKEN"]:
        raise ApiError("PHOTO_DISABLED", "服务器须先配置网页访问口令。", 503)
    if "record_photo_storage" in current_app.extensions:
        return current_app.extensions["record_photo_storage"]
    if not (re.fullmatch(r"[0-9a-fA-F]{32}", config["R2_ACCOUNT_ID"])
            and all(config[key] for key in ("R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"))):
        raise ApiError("PHOTO_DISABLED", "服务器尚未配置记录图床。", 503)
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise ApiError("PHOTO_DISABLED", "服务器尚未安装图床依赖。", 503) from exc
    client = boto3.client("s3", region_name="auto",
        endpoint_url=f"https://{config['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=config["R2_ACCESS_KEY_ID"], aws_secret_access_key=config["R2_SECRET_ACCESS_KEY"],
        config=Config(signature_version="s3v4", connect_timeout=3, read_timeout=8,
                      retries={"total_max_attempts": 2}))
    current_app.extensions["record_photo_storage"] = client
    return client


def record_for_photo(record_id):
    if not re.fullmatch(UUID_PATTERN, record_id):
        raise ApiError("INVALID_RECORD", "记录编号无效。")
    record = db.session.get(InferenceRecord, str(UUID(record_id)))
    if record is None:
        raise ApiError("RECORD_NOT_FOUND", "请先同步这条记录。", 404)
    return record


def validated_jpeg():
    if request.mimetype != "image/jpeg":
        raise ApiError("INVALID_IMAGE", "配图须为 JPEG。", 415)
    data = request.stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ApiError("IMAGE_TOO_LARGE", "图片超过 8 MiB。", 413)
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ApiError("PHOTO_DISABLED", "服务器尚未安装图片依赖。", 503) from exc
    try:
        with Image.open(BytesIO(data), formats=["JPEG"]) as image:
            if max(image.size) > 4096:
                raise ValueError("oversize")
            clean = ImageOps.exif_transpose(image).convert("RGB")
            clean.thumbnail((2048, 2048))
            output = BytesIO()
            clean.save(output, format="JPEG", quality=90)
            return output.getvalue()
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        raise ApiError("INVALID_IMAGE", "图片损坏或尺寸过大。") from exc


def object_key(record_id, digest):
    return f"record-photos/{record_id}/{digest}.jpg"


@api.put("/records/<record_id>/photo")
def attach_photo(record_id):
    record = record_for_photo(record_id)
    client = storage()
    data = validated_jpeg()
    digest = sha256(data).hexdigest()
    key = object_key(record.record_id, digest)
    changed = db.session.execute(update(InferenceRecord)
        .where(InferenceRecord.record_id == record.record_id, InferenceRecord.photo_sha256.is_(None))
        .values(photo_sha256=digest), execution_options={"synchronize_session": False}).rowcount
    if not changed:
        db.session.rollback()
        if record_for_photo(record_id).photo_sha256 != digest:
            raise ApiError("PHOTO_CONFLICT", "该记录已附有其他照片。", 409)
        return {"has_photo": True}
    try:
        client.put_object(Bucket=current_app.config["R2_BUCKET"], Key=key, Body=data, ContentType="image/jpeg")
    except Exception as exc:
        db.session.rollback()
        raise ApiError("PHOTO_STORAGE_ERROR", "图床写入失败，可稍后重试。", 503) from exc
    db.session.commit()
    return {"has_photo": True}, 201


@api.get("/records/<record_id>/photo")
def read_photo(record_id):
    record = record_for_photo(record_id)
    if not record.photo_sha256:
        raise ApiError("PHOTO_NOT_FOUND", "这条记录暂无配图。", 404)
    client = storage()
    try:
        obj = client.get_object(Bucket=current_app.config["R2_BUCKET"],
                                Key=object_key(record.record_id, record.photo_sha256))
        with closing(obj["Body"]) as stream:
            data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES or sha256(data).hexdigest() != record.photo_sha256:
                raise ValueError("photo digest mismatch")
    except Exception as exc:
        raise ApiError("PHOTO_STORAGE_ERROR", "暂时无法读取配图。", 503) from exc
    return Response(data, mimetype="image/jpeg")
