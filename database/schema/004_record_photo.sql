-- Run after migration 003_human_other_label. The previous backend can still read and write the table.
ALTER TABLE inference_record
    ADD COLUMN photo_sha256 VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL;
