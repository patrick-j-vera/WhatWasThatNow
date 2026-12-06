-- 0003_create_communication.sql
-- One row per message or meeting (email, call, minutes, letter).
-- sent_at, document_date and any event date in a passage stay separate (RULE-4).
-- kind is always known. An unknown date is NULL, never the literal string
-- 'unknown': an unknown sent_at is NULL with sent_at_precision = 'unknown',
-- while a known sent_at always carries a precision other than 'unknown'. The
-- communication_sent_at_unknown_check constraint enforces that pairing and
-- also rejects an empty or whitespace-only sent_at, so a real timestamp can
-- never be confused with an unknown date. An unknown time_zone is NULL.
-- reply_to_id is RESTRICT so a communication that is replied to cannot be
-- deleted out from under its replies. It is indexed because it is the one
-- self-referencing child column. See db/README.md for the
-- unknown convention and the sent_at_precision vocabulary.

CREATE TABLE communication (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL
    CONSTRAINT communication_kind_check
    CHECK (kind IN ('email', 'call', 'minutes', 'letter')),
  thread_key TEXT,
  reply_to_id INTEGER REFERENCES communication(id) ON DELETE RESTRICT,
  subject TEXT,
  sent_at TEXT,
  sent_at_precision TEXT
    CONSTRAINT communication_sent_at_precision_check
    CHECK (sent_at_precision IN
      ('second', 'minute', 'hour', 'day', 'month', 'year', 'unknown')),
  time_zone TEXT,
  document_date TEXT,
  bates_number TEXT,
  CONSTRAINT communication_sent_at_unknown_check
  CHECK (
    (sent_at IS NULL AND sent_at_precision IS 'unknown')
    OR (sent_at IS NOT NULL
        AND lower(trim(sent_at, ' ' || char(9) || char(10) || char(13)))
            NOT IN ('', 'unknown')
        AND sent_at_precision IS NOT NULL
        AND sent_at_precision <> 'unknown')
  )
);

CREATE INDEX idx_communication_sent_at ON communication(sent_at);
CREATE INDEX idx_communication_reply_to_id ON communication(reply_to_id);
