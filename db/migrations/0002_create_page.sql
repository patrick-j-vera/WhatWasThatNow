-- 0002_create_page.sql
-- One row per page of a source_file. A page is owned by its file, so deleting
-- a source_file cascades to its pages. text is NOT NULL: an empty string means
-- a page with no extracted text (a blank page, or a scan awaiting OCR), never
-- an unknown value. ocr_confidence is NULL for pages that were not OCR'd.

CREATE TABLE page (
  id INTEGER PRIMARY KEY,
  source_file_id INTEGER NOT NULL REFERENCES source_file(id) ON DELETE CASCADE,
  page_number INTEGER NOT NULL,
  text TEXT NOT NULL,
  ocr_confidence REAL
);
