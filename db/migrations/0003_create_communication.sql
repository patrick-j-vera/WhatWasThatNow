-- 0003_create_communication.sql
-- One row per message or meeting (email, call, minutes, letter).
-- sent_at, document_date and any event date in a passage stay separate (RULE-4).
-- kind is always known; the date/time columns are nullable because a value may
-- be unknown (RULE-3). reply_to_id is RESTRICT so a communication that is
-- replied to cannot be deleted out from under its replies. See db/README.md
-- for the unknown convention and the sent_at_precision vocabulary.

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
  bates_number TEXT
);

CREATE INDEX idx_communication_sent_at ON communication(sent_at);
