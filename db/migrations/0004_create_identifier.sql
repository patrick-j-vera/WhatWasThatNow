-- 0004_create_identifier.sql
-- A durable name for a sender, recipient or speaker: an email address, phone
-- number, alias, or speaker label. Participants point here rather than at
-- people, so a wrong merge is easy to undo. value is NOT NULL: an unknown
-- sender or recipient is the absence of a participant row, never a synthetic
-- identifier whose value is a placeholder (RULE-3). Email addresses and phone
-- numbers are durable identities, so (type, value) is unique for those types: a
-- re-import must reuse the existing identifier instead of splitting one
-- identity's history across two rows. The index compares
-- lower(trim(value, ' ' || char(9) || char(10) || char(13))), so a different
-- case or surrounding whitespace (space, tab, LF, CR) cannot create a second
-- row for one address; importers should still store values trimmed and
-- lower-case. Alias
-- and speaker label values may legitimately repeat (many transcripts have a
-- "Speaker 1"), so the unique index is partial.

CREATE TABLE identifier (
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL
    CONSTRAINT identifier_type_check
    CHECK (type IN ('email', 'phone', 'alias', 'speaker label')),
  value TEXT NOT NULL,
  is_shared INTEGER NOT NULL DEFAULT 0
    CONSTRAINT identifier_is_shared_check
    CHECK (is_shared IN (0, 1))
);

CREATE UNIQUE INDEX idx_identifier_type_value_unique
  ON identifier(
    type,
    lower(trim(value, ' ' || char(9) || char(10) || char(13)))
  )
  WHERE type IN ('email', 'phone');
