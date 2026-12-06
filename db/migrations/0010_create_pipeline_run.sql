-- 0010_create_pipeline_run.sql
-- One row per processing step applied to a source_file. status is always one
-- of the four values below; error is NULL on success and set only when the
-- step failed. Deleting a source_file cascades to its run history.

CREATE TABLE pipeline_run (
  id INTEGER PRIMARY KEY,
  source_file_id INTEGER NOT NULL REFERENCES source_file(id) ON DELETE CASCADE,
  step TEXT NOT NULL,
  version TEXT NOT NULL,
  status TEXT NOT NULL
    CONSTRAINT pipeline_run_status_check
    CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
  error TEXT
);

CREATE INDEX idx_pipeline_run_source_file_id ON pipeline_run(source_file_id);
