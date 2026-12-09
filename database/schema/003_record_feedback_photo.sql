-- Apply once after migration 002 on MySQL 8.
ALTER TABLE inference_record
    DROP CHECK ck_record_correction_state,
    ADD COLUMN outside_scope BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN photo_sha256 VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    ADD CONSTRAINT ck_record_feedback_state CHECK ((outside_scope = 0 AND corrected_id IS NULL AND corrected_at IS NULL AND revision = 0) OR (corrected_at IS NOT NULL AND revision > 0 AND ((outside_scope = 1 AND corrected_id IS NULL) OR (outside_scope = 0 AND corrected_id IS NOT NULL))));
