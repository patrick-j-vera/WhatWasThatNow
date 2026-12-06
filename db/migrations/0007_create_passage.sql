-- 0007_create_passage.sql
-- A span of quoted or statement text inside a communication, located on a
-- page. Its text is full-text indexed by passage_fts (0008). page_id is
-- RESTRICT so a cited page cannot be removed while a passage still points at
-- it (RULE-2); communication_id cascades because a passage belongs to its
-- communication.

CREATE TABLE passage (
  id INTEGER PRIMARY KEY,
  communication_id INTEGER NOT NULL REFERENCES communication(id) ON DELETE CASCADE,
  page_id INTEGER NOT NULL REFERENCES page(id) ON DELETE RESTRICT,
  text TEXT NOT NULL
);

CREATE INDEX idx_passage_page_id ON passage(page_id);
CREATE INDEX idx_passage_communication_id ON passage(communication_id);
