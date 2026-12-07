-- 0007_create_passage.sql
-- A span of quoted or statement text inside a communication, located on a
-- page. Its text is full-text indexed by passage_fts (0008). A passage is a
-- derived citation: it cascades from both its communication and its page, so
-- deleting a source_file (whose pages cascade) also removes the passages cited
-- on those pages instead of failing on a dangling reference (RULE-2).

CREATE TABLE passage (
  id INTEGER PRIMARY KEY,
  communication_id INTEGER NOT NULL REFERENCES communication(id) ON DELETE CASCADE,
  page_id INTEGER NOT NULL REFERENCES page(id) ON DELETE CASCADE,
  text TEXT NOT NULL
);

CREATE INDEX idx_passage_page_id ON passage(page_id);
CREATE INDEX idx_passage_communication_id ON passage(communication_id);
