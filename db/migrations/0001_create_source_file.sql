-- 0001_create_source_file.sql
-- One row per original file the pipeline has fingerprinted and stored.
-- sha256 is UNIQUE (RULE-1): re-importing the same file adds no duplicate
-- because the unique constraint rejects the second row.

CREATE TABLE source_file (
  id INTEGER PRIMARY KEY,
  sha256 TEXT NOT NULL UNIQUE,
  filename TEXT NOT NULL,
  mime_type TEXT NOT NULL,
  storage_key TEXT NOT NULL,
  page_count INTEGER NOT NULL,
  imported_at TEXT NOT NULL
);
