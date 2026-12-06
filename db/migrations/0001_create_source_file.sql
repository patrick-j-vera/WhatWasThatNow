-- 0001_create_source_file.sql
-- One row per original file the pipeline has fingerprinted and stored.
-- sha256 is UNIQUE (RULE-1): re-importing the same file adds no duplicate
-- because the unique constraint rejects the second row. It must be a real
-- lower-case SHA-256 fingerprint, never a blank or placeholder value, so a
-- file whose hash could not be computed cannot occupy the unique slot.

CREATE TABLE source_file (
  id INTEGER PRIMARY KEY,
  sha256 TEXT NOT NULL UNIQUE
    CONSTRAINT source_file_sha256_check
    CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
  filename TEXT NOT NULL,
  mime_type TEXT NOT NULL,
  storage_key TEXT NOT NULL,
  page_count INTEGER NOT NULL,
  imported_at TEXT NOT NULL
);
