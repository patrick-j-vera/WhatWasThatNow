# Database migrations

Numbered, forward-only SQL migrations for Cloudflare D1 (SQLite with FTS5).
Each file is one logical change. The runner in `scripts/setup.py` applies each
file once and records its version in a `schema_migrations` table; it never
re-runs a recorded file and never drops and recreates an existing table. The
P2 tables below are created by this phase; tables for later phases (person,
statement, note, ...) arrive in their own migrations later.

## Migrations

| File | Creates |
|------|---------|
| `0001_create_source_file.sql` | `source_file` |
| `0002_create_page.sql` | `page`, unique `(source_file_id, page_number)` |
| `0003_create_communication.sql` | `communication`, indexes `idx_communication_sent_at`, `idx_communication_reply_to_id` |
| `0004_create_identifier.sql` | `identifier`, partial unique index `idx_identifier_type_value_unique` |
| `0005_create_appearance.sql` | `appearance`, unique `(communication_id, source_file_id, position)`, index `idx_appearance_source_file_id` |
| `0006_create_participant.sql` | `participant`, index `idx_participant_identifier_id` |
| `0007_create_passage.sql` | `passage`, indexes `idx_passage_page_id`, `idx_passage_communication_id` |
| `0008_create_passage_fts.sql` | `passage_fts` (FTS5 virtual table) and its three sync triggers |
| `0009_create_correction.sql` | `correction` |
| `0010_create_pipeline_run.sql` | `pipeline_run`, index `idx_pipeline_run_source_file_id` |

`source_file.sha256` is constrained to exactly 64 lower-case hexadecimal
characters, so a blank, placeholder or truncated fingerprint can never take
up the `UNIQUE` slot a real file needs.

`identifier` also has a partial unique index over
`(type, normalized value)` for `email` and `phone` only, so an address or
number is stored once while `alias` and `speaker label` values may repeat
across documents. For `email` the comparison is
`lower(trim(value, ' ' || char(9) || char(10) || char(13)))`, so case and
surrounding space, tab, LF or CR do not create a second row. For `phone` the
index additionally removes spaces, dashes, parentheses and a leading plus, so
`+1 555 010 0182`, `(555) 010-0182` and `+15550100182` compare equal.
Importers should still store addresses trimmed and lower-case, and phone
numbers in canonical E.164 form without spaces, dashes or parentheses (for
example `+15550100182`).

`appearance` has a surrogate `id` and is unique on
`(communication_id, source_file_id, position)`: one communication can be
placed more than once in the same file (its own email plus a quoted copy
inside a later reply), and `is_quoted` says which placement is the quote.
`start_page` must be at least 1, `start_page` may not exceed `end_page`, both
offsets are non-negative, and a single-page span may not end before it starts.

`participant` is a join table with a composite primary key instead of a
surrogate `id`, keyed by `(communication_id, identifier_id, role)`. Its leading
`communication_id` column is served by the primary-key index, so no separate
index on it exists. Likewise `page.source_file_id` is served by the leading
column of the `UNIQUE (source_file_id, page_number)` index, so no separate
index on it exists.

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
unknown. SQL `NULL` is the only representation of an unknown value, never an
empty string `''`, a zero `0`, or the literal string `'unknown'`. The sample
answer key writes `"unknown"` for `bcc`, `sent_date`, `sender` and
`recipients`; an importer maps those to `NULL`.

- `NULL` means both "looked for and not found" and "not applicable"; the
  schema does not invent a second marker. `ocr_confidence` is `NULL` on a page
  that was never OCR'd, `error` is `NULL` on a successful step, `reply_to_id`
  is `NULL` when a communication is not a reply, and an unknown `time_zone`,
  `document_date`, `subject` or `bates_number` is `NULL`.
- An unknown sent date is the pair `sent_at = NULL` with
  `sent_at_precision = 'unknown'`. A known sent date is a non-NULL `sent_at`
  with a precision other than `unknown`, such as
  `sent_at = '2026-11-12T09:14:00-05:00'` with `sent_at_precision = 'second'`.
  A `CHECK` (`communication_sent_at_unknown_check`) rejects every other
  combination, including the literal string `'unknown'` (in any case or with
  surrounding space, tab, LF or CR) and an empty or whitespace-only
  `sent_at`.
- `sent_at_precision` says how precisely a timestamp is known: `second` is an
  exact timestamp (the answer key's `sent_date_precision: "second"`), `day`
  and `month` say only that unit is known, and `unknown` says no date is known.
- An unknown sender or recipient is recorded as the absence of a `participant`
  row (there is no identifier to point at), never as a synthetic identifier
  with a placeholder value. `identifier_value_check` rejects a value that is
  blank, whitespace-only, or `'unknown'` in any case.

## Foreign keys and deletion

`PRAGMA foreign_keys = ON` is always enabled. Deletes may not silently orphan
a child row:

- `ON DELETE CASCADE` for rows owned by their parent: `page` ← `source_file`,
  `appearance` ← `communication`/`source_file`, `participant` ←
  `communication`, `passage` ← `communication`/`page`.
- `ON DELETE SET NULL` for a log that outlives what it describes:
  `pipeline_run.source_file_id` becomes `NULL`, so deleting a `source_file`
  removes its pages (and the passages cited on them) while keeping its
  run history.
- `ON DELETE RESTRICT` for rows that reference a durable parent: a
  `communication` that is replied to, and an `identifier` in use.

`page` is unique on `(source_file_id, page_number)`, so re-extracting a file
cannot create two pages with the same number for one file.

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
4. Extend `tests/test_migrations.py` if the change affects the migrated shape
   (tables, columns, enumerated values) the smoke tests assert.
5. Add a case to `tests/test_schema_constraints.py` for every new invariant -
   uniqueness, `CHECK`, cascade, `RESTRICT` or trigger - so the constraint is
   proven by inserting, updating and deleting, not by reading DDL text. Its
   `tests/schema_support.py` helper builds a throwaway migrated database.
