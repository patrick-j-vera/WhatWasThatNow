-- 0005_create_appearance.sql
-- Where a communication sits inside a source file: the page and character
-- span, its position among that file's communications, and whether it is a
-- quoted block. One communication can be placed more than once in the same
-- file (its own email plus a quoted copy inside a later reply), so the row has
-- a surrogate id and placement is unique on
-- (communication_id, source_file_id, position). The span CHECK keeps every
-- citation openable: pages start at 1, the span never runs backwards, and
-- offsets are non-negative. Both parents cascade: an appearance is only a
-- placement and must not outlive either the communication or the file it
-- places it in.

CREATE TABLE appearance (
  id INTEGER PRIMARY KEY,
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
  CONSTRAINT appearance_span_check
  CHECK (
    start_page >= 1
    AND start_page <= end_page
    AND start_offset >= 0
    AND end_offset >= 0
    AND (start_page < end_page OR end_offset >= start_offset)
  ),
  CONSTRAINT appearance_position_check
  CHECK (position >= 0),
  UNIQUE (communication_id, source_file_id, position)
);

CREATE INDEX idx_appearance_source_file_id ON appearance(source_file_id);
