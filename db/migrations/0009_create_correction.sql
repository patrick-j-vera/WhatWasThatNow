-- 0009_create_correction.sql
-- An append-only log of a manual correction to a stored value. Corrections are
-- never overwritten by reruns (RULE-7), so each change adds a row instead of
-- editing one. table_name and record_id point at the corrected row without a
-- foreign key because a correction may target a table added in a later phase.
-- old_value and new_value follow the unknown convention (db/README.md).

CREATE TABLE correction (
  id INTEGER PRIMARY KEY,
  table_name TEXT NOT NULL,
  record_id INTEGER NOT NULL,
  field TEXT NOT NULL,
  old_value TEXT,
  new_value TEXT,
  corrected_at TEXT NOT NULL
);
