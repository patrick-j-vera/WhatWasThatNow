-- 0008_create_passage_fts.sql
-- Full-text index over passage.text. passage_fts is an external-content FTS5
-- table: it stores no text of its own and reads it from the passage table.
-- The linkage is the rowid: passage_fts.rowid always equals passage.id
-- (declared here as content_rowid='id'). The three triggers keep the index in
-- step with passage on insert, update and delete.

CREATE VIRTUAL TABLE passage_fts USING fts5(
  text,
  content='passage',
  content_rowid='id'
);

CREATE TRIGGER passage_after_insert AFTER INSERT ON passage BEGIN
  INSERT INTO passage_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER passage_after_delete AFTER DELETE ON passage BEGIN
  INSERT INTO passage_fts(passage_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;

CREATE TRIGGER passage_after_update AFTER UPDATE ON passage BEGIN
  INSERT INTO passage_fts(passage_fts, rowid, text) VALUES ('delete', old.id, old.text);
  INSERT INTO passage_fts(rowid, text) VALUES (new.id, new.text);
END;
