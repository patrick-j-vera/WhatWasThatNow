-- 0004_create_identifier.sql
-- A durable name for a sender, recipient or speaker: an email address, phone
-- number, alias, or speaker label. Participants point here rather than at
-- people, so a wrong merge is easy to undo. value is NOT NULL: an unknown
-- sender or recipient is the absence of a participant row, never a synthetic
-- identifier whose value is a placeholder (RULE-3).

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
