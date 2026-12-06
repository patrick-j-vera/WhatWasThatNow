# Database migrations

Numbered, forward-only SQL migrations for Cloudflare D1 (SQLite with FTS5).
Each file is one logical change. A migration runner applies each file once and
records its version; it never re-runs a recorded file and never drops and
recreates an existing table. The P2 tables below are created by this phase;
tables for later phases (person, statement, note, ...) arrive in their own
migrations later.

## Migrations

| File | Creates |
|------|---------|
| `0001_create_source_file.sql` | `source_file` |
| `0002_create_page.sql` | `page` |
| `0003_create_communication.sql` | `communication`, index `idx_communication_sent_at` |
| `0004_create_identifier.sql` | `identifier` |
| `0005_create_appearance.sql` | `appearance`, indexes `idx_appearance_source_file_id`, `idx_appearance_communication_id` |
| `0006_create_participant.sql` | `participant`, indexes `idx_participant_identifier_id`, `idx_participant_communication_id` |
| `0007_create_passage.sql` | `passage`, indexes `idx_passage_page_id`, `idx_passage_communication_id` |
| `0008_create_passage_fts.sql` | `passage_fts` (FTS5 virtual table) and its three sync triggers |
| `0009_create_correction.sql` | `correction` |
| `0010_create_pipeline_run.sql` | `pipeline_run`, index `idx_pipeline_run_source_file_id` |

`appearance` and `participant` are join tables, so they have composite primary
keys instead of a surrogate `id`: `appearance` is keyed by
`(communication_id, source_file_id)`, and `participant` by
`(communication_id, identifier_id, role)`.

## Enumerated values

| Column | Allowed values |
|--------|----------------|
| `communication.kind` | `email`, `call`, `minutes`, `letter` |
| `participant.role` | `author`, `sender`, `speaker`, `to`, `cc`, `bcc`, `attendee`, `mentioned` |
| `identifier.type` | `email`, `phone`, `alias`, `speaker label` |
| `pipeline_run.status` | `pending`, `running`, `succeeded`, `failed` |
| `communication.sent_at_precision` | `second`, `minute`, `hour`, `day`, `month`, `year`, `unknown` |

Each is enforced by a `CHECK` constraint.

## Unknown convention (RULE-3)

Never guess a missing date, time zone, sender or recipient; store it as
unknown. A missing value is represented explicitly, never as an empty string
`''` or a zero `0`. This is the same vocabulary the sample answer key uses:

- The literal string `unknown` (lowercase) is how a text value that was looked
  for and not found is recorded, exactly as the answer key writes `"unknown"`
  for `bcc`, `sent_date`, `sender` and `recipients`. For example an unknown
  sent date is stored as `sent_at = 'unknown'` with
  `sent_at_precision = 'unknown'`, which is distinguishable from a real
  timestamp such as `sent_at = '2026-11-12T09:14:00-05:00'` with
  `sent_at_precision = 'second'`.
- `sent_at_precision` says how precisely a timestamp is known: `second` is an
  exact timestamp (the answer key's `sent_date_precision: "second"`), `day`
  and `month` say only that unit is known, and `unknown` says no date is known.
- SQL `NULL` is reserved for "not applicable", not for "looked for and not
  found": `ocr_confidence` is `NULL` on a page that was never OCR'd, `error`
  is `NULL` on a successful step, and `reply_to_id` is `NULL` when a
  communication is not a reply. An unknown sender or recipient is recorded as
  the absence of a `participant` row (there is no identifier to point at),
  never as a synthetic identifier with a placeholder value.

## Foreign keys and deletion

`PRAGMA foreign_keys = ON` is always enabled. Deletes may not silently orphan
a child row:

- `ON DELETE CASCADE` for rows owned by their parent: `page` ← `source_file`,
  `appearance` ← `communication`/`source_file`, `participant` ←
  `communication`, `passage` ← `communication`, `pipeline_run` ←
  `source_file`.
- `ON DELETE RESTRICT` for rows that reference a durable parent: a
  `communication` that is replied to, an `identifier` in use, and a `page`
  cited by a `passage`.

## Full-text index

`passage_fts` is an external-content FTS5 table over `passage.text`. It stores
no text of its own; the linkage is the rowid, so `passage_fts.rowid` is always
`passage.id` (declared with `content_rowid='id'`). Triggers
`passage_after_insert`, `passage_after_update` and `passage_after_delete` keep
the index in step with `passage`.

## Adding a migration in a later phase

1. Add the next numbered file, e.g. `db/migrations/0011_create_person.sql`,
   using the next unused number; never renumber or edit an applied file.
2. Keep one logical change per file, forward-only, no `DROP`/recreate.
3. Add the table to the list above and document any new enumerated values and
   unknown/`NULL` semantics.
4. Extend `tests/test_migrations.py` if the change affects what the smoke
   tests assert.
