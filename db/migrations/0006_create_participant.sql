-- 0006_create_participant.sql
-- Who played what role in a communication. Roles point at identifiers, not
-- people. identifier_id is RESTRICT so an identifier in use cannot be deleted
-- out from under its history; communication_id cascades because a participant
-- row has no meaning once its communication is gone.

CREATE TABLE participant (
  communication_id INTEGER NOT NULL REFERENCES communication(id) ON DELETE CASCADE,
  identifier_id INTEGER NOT NULL REFERENCES identifier(id) ON DELETE RESTRICT,
  role TEXT NOT NULL
    CONSTRAINT participant_role_check
    CHECK (role IN ('author', 'sender', 'speaker', 'to', 'cc', 'bcc',
                    'attendee', 'mentioned')),
  PRIMARY KEY (communication_id, identifier_id, role)
);

CREATE INDEX idx_participant_identifier_id ON participant(identifier_id);
CREATE INDEX idx_participant_communication_id ON participant(communication_id);
