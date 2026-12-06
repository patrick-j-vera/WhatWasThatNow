-- 0005_create_appearance.sql
-- Where a communication sits inside a source file: the page and character
-- span, its position among that file's communications, and whether it is a
-- quoted block. A communication has at most one appearance per source file.
-- Both parents cascade: an appearance is only a placement and must not outlive
-- either the communication or the file it places it in.

CREATE TABLE appearance (
  communication_id INTEGER NOT NULL REFERENCES communication(id) ON DELETE CASCADE,
  source_file_id INTEGER NOT NULL REFERENCES source_file(id) ON DELETE CASCADE,
  start_page INTEGER NOT NULL,
  start_offset INTEGER NOT NULL,
  end_page INTEGER NOT NULL,
  end_offset INTEGER NOT NULL,
  position INTEGER NOT NULL,
  is_quoted INTEGER NOT NULL DEFAULT 0
    CONSTRAINT appearance_is_quoted_check
    CHECK (is_quoted IN (0, 1)),
  PRIMARY KEY (communication_id, source_file_id)
);

CREATE INDEX idx_appearance_source_file_id ON appearance(source_file_id);
CREATE INDEX idx_appearance_communication_id ON appearance(communication_id);
