-- 0002_create_page.sql
-- One row per page of a source_file. A page is owned by its file, so deleting
-- a source_file cascades to its pages. text is NOT NULL: an empty string means
-- a page with no extracted text (a blank page, or a scan awaiting OCR), never
-- an unknown value. ocr_confidence is NULL for pages that were not OCR'd.
-- page_number is unique per file, so re-extracting a file cannot create a
-- second page 3 that makes a citation ambiguous.

CREATE TABLE page (
  id INTEGER PRIMARY KEY,
  source_file_id INTEGER NOT NULL REFERENCES source_file(id) ON DELETE CASCADE,
  page_number INTEGER NOT NULL,
  text TEXT NOT NULL,
  ocr_confidence REAL,
  UNIQUE (source_file_id, page_number)
);
-- No separate index on source_file_id: the UNIQUE constraint above already
-- backs a lookup by its leading column, so a dedicated index would be redundant.
