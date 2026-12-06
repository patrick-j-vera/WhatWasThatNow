-- 0004_create_identifier.sql
-- A durable name for a sender, recipient or speaker: an email address, phone
-- number, alias, or speaker label. Participants point here rather than at
-- people, so a wrong merge is easy to undo. value is NOT NULL and the
-- identifier_value_check constraint rejects a blank, whitespace-only or
-- 'unknown' value: an unknown sender or recipient is the absence of a
-- participant row, never a synthetic identifier with a placeholder value
-- (RULE-3). Email addresses and phone numbers are durable identities, so
-- (type, value) is unique for those types: a re-import must reuse the existing
-- identifier instead of splitting one identity's history across two rows. The
-- index compares lower(trim(value, ' ' || char(9) || char(10) || char(13))) for
-- email, so a different case or surrounding whitespace (space, tab, LF, CR)
-- cannot create a second row for one address; importers should still store
-- addresses trimmed and lower-case. For phone it removes spaces, dashes,
-- parentheses and a leading plus, so a punctuation variant of the same number
-- cannot create a second row. Phone values are stored in canonical E.164 form
-- (see db/README.md). Alias and speaker label values may legitimately repeat
-- (many transcripts have a "Speaker 1"), so the unique index is partial.

CREATE TABLE identifier (
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL
    CONSTRAINT identifier_type_check
    CHECK (type IN ('email', 'phone', 'alias', 'speaker label')),
  value TEXT NOT NULL
    CONSTRAINT identifier_value_check
    CHECK (
      lower(trim(value, ' ' || char(9) || char(10) || char(13)))
        NOT IN ('', 'unknown')
    ),
  is_shared INTEGER NOT NULL DEFAULT 0
    CONSTRAINT identifier_is_shared_check
    CHECK (is_shared IN (0, 1))
);

CREATE UNIQUE INDEX idx_identifier_type_value_unique
  ON identifier(
    type,
    CASE
      WHEN type = 'phone' THEN
        ltrim(
          replace(
            replace(
              replace(
                replace(
                  lower(trim(value, ' ' || char(9) || char(10) || char(13))),
                  ' ', ''),
                '-', ''),
              '(', ''),
            ')', ''),
          '+')
      ELSE lower(trim(value, ' ' || char(9) || char(10) || char(13)))
    END
  )
  WHERE type IN ('email', 'phone');
