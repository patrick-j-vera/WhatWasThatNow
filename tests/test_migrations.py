"""Smoke tests for the P2-T1 database migrations.

Every test applies the numbered SQL files in ``db/migrations/`` to a throwaway
SQLite database in a temporary directory, using only the standard library
``sqlite3`` module (with FTS5). The migrations are written for Cloudflare D1's
SQLite dialect, so the same SQL applies here unmodified.

A tiny in-test migration runner mimics what the real setup script (P2-T2) will
do: it records applied versions in a ``schema_migrations`` table and skips any
file it has already applied, which is what makes reapplying the recorded set a
no-op.
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"

# Every table the plan names for P2, mapped to its listed columns.
EXPECTED_COLUMNS = {
    "source_file": [
        "id", "sha256", "filename", "mime_type", "storage_key",
        "page_count", "imported_at",
    ],
    "page": [
        "id", "source_file_id", "page_number", "text", "ocr_confidence",
    ],
    "communication": [
        "id", "kind", "thread_key", "reply_to_id", "subject", "sent_at",
        "sent_at_precision", "time_zone", "document_date", "bates_number",
    ],
    "appearance": [
        "id", "communication_id", "source_file_id", "start_page",
        "start_offset", "end_page", "end_offset", "position", "is_quoted",
    ],
    "identifier": ["id", "type", "value", "is_shared"],
    "participant": ["communication_id", "identifier_id", "role"],
    "passage": ["id", "communication_id", "page_id", "text"],
    "correction": [
        "id", "table_name", "record_id", "field", "old_value", "new_value",
        "corrected_at",
    ],
    "pipeline_run": ["id", "source_file_id", "step", "version", "status", "error"],
}

# Enumerated columns: the statement, the outside-set parameters that must be
# rejected, and the in-set parameters that must be accepted.
ENUM_CASES = [
    (
        "communication.kind",
        "INSERT INTO communication (kind, sent_at_precision)"
        " VALUES (?, 'unknown')",
        ("postcard",),
        ("call",),
    ),
    (
        "communication.sent_at_precision",
        "INSERT INTO communication (kind, sent_at, sent_at_precision)"
        " VALUES ('email', '2026-11-12T09:14:00-05:00', ?)",
        ("fortnight",),
        ("month",),
    ),
    (
        "participant.role",
        "INSERT INTO participant (communication_id, identifier_id, role)"
        " SELECT (SELECT MIN(id) FROM communication),"
        " (SELECT MIN(id) FROM identifier), ?",
        ("bystander",),
        ("attendee",),
    ),
    (
        "identifier.type",
        "INSERT INTO identifier (type, value, is_shared) VALUES (?, ?, 0)",
        ("username", "x@example.com"),
        ("speaker label", "Alice"),
    ),
    (
        "pipeline_run.status",
        "INSERT INTO pipeline_run (source_file_id, step, version, status)"
        " SELECT (SELECT MIN(id) FROM source_file), 'step', 'v1', ?",
        ("exploded",),
        ("succeeded",),
    ),
]


def migration_files():
    """Return the migration files in apply order."""
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def apply_migrations(connection, directory=None):
    """Apply unapplied migrations and return the versions applied this pass."""
    directory = directory or MIGRATIONS_DIR
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY)"
    )
    applied = []
    for path in sorted(directory.glob("*.sql")):
        version = path.name
        seen = connection.execute(
            "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
        ).fetchone()
        if seen is None:
            connection.executescript(path.read_text(encoding="utf-8"))
            connection.execute(
                "INSERT INTO schema_migrations (version) VALUES (?)", (version,)
            )
            applied.append(version)
    return applied


class MigrationsTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        db_path = Path(self.tmpdir.name) / "test.sqlite"
        self.connection = sqlite3.connect(db_path)
        self.addCleanup(self.connection.close)
        self.connection.execute("PRAGMA foreign_keys = ON")

    def table_columns(self, table):
        return [
            row[1]
            for row in self.connection.execute(f"PRAGMA table_info({table})")
        ]

    def insert_source_file(self, sha256=None, filename=None):
        sha256 = "a" * 64 if sha256 is None else sha256
        filename = filename or "sample.pdf"
        cursor = self.connection.execute(
            "INSERT INTO source_file (sha256, filename, mime_type, storage_key,"
            " page_count, imported_at) VALUES (?, ?, ?, ?, ?, ?)",
            (sha256, filename, "application/pdf", "store/sample.pdf", 1,
             "2026-11-12T09:00:00Z"),
        )
        return cursor.lastrowid

    def insert_page(self, source_file_id, page_number=1):
        cursor = self.connection.execute(
            "INSERT INTO page (source_file_id, page_number, text, ocr_confidence)"
            " VALUES (?, ?, ?, ?)",
            (source_file_id, page_number, "page text", 0.99),
        )
        return cursor.lastrowid

    def insert_communication(self, kind="email", sent_at="2026-11-12T09:14:00-05:00",
                             sent_at_precision="second"):
        cursor = self.connection.execute(
            "INSERT INTO communication (kind, sent_at, sent_at_precision)"
            " VALUES (?, ?, ?)",
            (kind, sent_at, sent_at_precision),
        )
        return cursor.lastrowid

    def insert_identifier(self, type_="email", value="someone@example.com"):
        cursor = self.connection.execute(
            "INSERT INTO identifier (type, value, is_shared) VALUES (?, ?, 0)",
            (type_, value),
        )
        return cursor.lastrowid

    def insert_passage(self, communication_id, page_id, text):
        cursor = self.connection.execute(
            "INSERT INTO passage (communication_id, page_id, text) VALUES (?, ?, ?)",
            (communication_id, page_id, text),
        )
        return cursor.lastrowid

    def insert_appearance(self, communication_id, source_file_id,
                          start_page=1, start_offset=0, end_page=1,
                          end_offset=10, position=0, is_quoted=0):
        cursor = self.connection.execute(
            "INSERT INTO appearance (communication_id, source_file_id,"
            " start_page, start_offset, end_page, end_offset, position,"
            " is_quoted) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (communication_id, source_file_id, start_page, start_offset,
             end_page, end_offset, position, is_quoted),
        )
        return cursor.lastrowid


class ApplyOrderTest(MigrationsTest):
    def test_migrations_apply_in_order_to_an_empty_database(self):
        applied = apply_migrations(self.connection)
        self.assertEqual(applied, [p.name for p in migration_files()])

    def test_reapplying_the_recorded_set_is_a_no_op(self):
        apply_migrations(self.connection)
        self.assertEqual(apply_migrations(self.connection), [])


class SchemaTest(MigrationsTest):
    def setUp(self):
        super().setUp()
        apply_migrations(self.connection)

    def test_every_plan_table_exists_with_listed_columns(self):
        for table, columns in EXPECTED_COLUMNS.items():
            self.assertEqual(
                self.table_columns(table), columns,
                f"unexpected columns for {table}",
            )

    def test_passage_fts_supports_match_queries(self):
        source_file_id = self.insert_source_file()
        page_id = self.insert_page(source_file_id)
        communication_id = self.insert_communication()
        passage_id = self.insert_passage(
            communication_id, page_id, "the battery pack inspection"
        )
        matched = {
            row[0]
            for row in self.connection.execute(
                "SELECT rowid FROM passage_fts WHERE passage_fts MATCH ?",
                ("battery",),
            )
        }
        self.assertEqual(matched, {passage_id})

    def test_foreign_key_violation_is_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "INSERT INTO page (source_file_id, page_number, text)"
                " VALUES (?, 1, 'page text')",
                (999,),
            )

    def test_foreign_keys_are_declared_on_children(self):
        expected = {
            "page": ["source_file"],
            "appearance": ["communication", "source_file"],
            "participant": ["communication", "identifier"],
            "passage": ["communication", "page"],
            "pipeline_run": ["source_file"],
            "communication": ["communication"],  # reply_to_id self-reference
        }
        for table, parents in expected.items():
            referenced = {
                row[2]
                for row in self.connection.execute(
                    f"PRAGMA foreign_key_list({table})"
                )
            }
            for parent in parents:
                self.assertIn(parent, referenced, f"{table} -> {parent}")


class FtsTest(MigrationsTest):
    def setUp(self):
        super().setUp()
        apply_migrations(self.connection)
        self.source_file_id = self.insert_source_file()
        self.page_id = self.insert_page(self.source_file_id)
        self.communication_id = self.insert_communication()

    def match_passage_ids(self, query):
        return {
            row[0]
            for row in self.connection.execute(
                "SELECT rowid FROM passage_fts WHERE passage_fts MATCH ?", (query,)
            )
        }

    def test_insert_update_and_delete_keep_the_index_in_step(self):
        passage_id = self.insert_passage(
            self.communication_id, self.page_id, "the battery pack inspection"
        )
        self.assertIn(passage_id, self.match_passage_ids("battery"))

        self.connection.execute(
            "UPDATE passage SET text = 'the launch readiness note' WHERE id = ?",
            (passage_id,),
        )
        self.assertIn(passage_id, self.match_passage_ids("launch"))
        self.assertNotIn(passage_id, self.match_passage_ids("battery"))

        self.connection.execute("DELETE FROM passage WHERE id = ?", (passage_id,))
        self.assertNotIn(passage_id, self.match_passage_ids("launch"))


class ConstraintTest(MigrationsTest):
    def setUp(self):
        super().setUp()
        apply_migrations(self.connection)

    def test_unique_sha256_rejects_a_duplicate_fingerprint(self):
        self.insert_source_file(sha256="b" * 64)
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_source_file(sha256="b" * 64)

    def test_sha256_must_be_a_lower_case_hex_fingerprint(self):
        valid = self.insert_source_file(sha256="0123456789abcdef" * 4)
        self.assertIsNotNone(valid)
        for value in ("", "unknown", "a" * 63, "a" * 65, "A" * 64,
                      "g" * 64, " " + "a" * 64,
                      "unknown".ljust(64, "a")):
            with self.subTest(sha256=value):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_source_file(sha256=value)

    def test_identifier_values_cannot_be_blank_or_a_placeholder(self):
        for type_, value in (("email", ""), ("email", "   "),
                             ("phone", "\t"), ("speaker label", "\n"),
                             ("alias", "unknown"), ("email", "UNKNOWN"),
                             ("phone", " unknown ")):
            with self.subTest(type_=type_, value=value):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_identifier(type_, value)
        self.insert_identifier("alias", "unknown@example.com")

    def test_phone_punctuation_variants_are_the_same_number(self):
        self.insert_identifier("phone", "+1 555 010 0182")
        for value in ("+15550100182", "+1 (555) 010-0182",
                      "1-555-010-0182"):
            with self.subTest(value=value):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_identifier("phone", value)
        self.insert_identifier("phone", "+15550100183")

    def test_appearance_span_must_be_openable_and_ordered(self):
        source_file_id = self.insert_source_file()
        communication_id = self.insert_communication()

        self.insert_appearance(
            communication_id, source_file_id,
            start_page=1, start_offset=4, end_page=2, end_offset=0, position=0,
        )
        self.insert_appearance(
            communication_id, source_file_id,
            start_page=1, start_offset=4, end_page=1, end_offset=9, position=1,
        )

        rejected = [
            dict(start_page=0, start_offset=0, end_page=1, end_offset=1),
            dict(start_page=2, start_offset=0, end_page=1, end_offset=1),
            dict(start_page=1, start_offset=-1, end_page=1, end_offset=1),
            dict(start_page=1, start_offset=0, end_page=1, end_offset=-1),
            dict(start_page=1, start_offset=9, end_page=1, end_offset=8),
        ]
        for index, span in enumerate(rejected):
            with self.subTest(span=span):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_appearance(
                        communication_id, source_file_id, position=10 + index,
                        **span
                    )
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_appearance(
                communication_id, source_file_id, position=-1
            )

    def test_a_communication_can_have_its_own_and_a_quoted_placement(self):
        source_file_id = self.insert_source_file()
        communication_id = self.insert_communication()
        own_id = self.insert_appearance(
            communication_id, source_file_id, position=0, is_quoted=0
        )
        quoted_id = self.insert_appearance(
            communication_id, source_file_id, start_page=2, start_offset=0,
            end_page=2, end_offset=20, position=1, is_quoted=1,
        )
        self.assertNotEqual(own_id, quoted_id)
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_appearance(
                communication_id, source_file_id, position=1, is_quoted=1
            )

    def test_unique_identifier_rejects_a_duplicate_address_or_number(self):
        self.insert_identifier("email", "someone@example.com")
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_identifier("email", "someone@example.com")

        self.insert_identifier("phone", "+15551234567")
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_identifier("phone", "+15551234567")

    def test_identifier_addresses_ignore_case_and_surrounding_whitespace(self):
        self.insert_identifier("email", "someone@example.com")
        for value in ("Someone@Example.com", " someone@example.com ",
                       "\tsomeone@example.com"):
            with self.subTest(value=value):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_identifier("email", value)

    def test_repeated_speaker_labels_are_allowed(self):
        first = self.insert_identifier("speaker label", "Speaker 1")
        second = self.insert_identifier("speaker label", "Speaker 1")
        self.assertNotEqual(first, second)

    def test_page_numbers_are_unique_within_a_file(self):
        first_file = self.insert_source_file(sha256="c" * 64)
        second_file = self.insert_source_file(sha256="d" * 64)
        self.insert_page(first_file, page_number=1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_page(first_file, page_number=1)
        self.insert_page(second_file, page_number=1)

    def test_each_enumerated_check_rejects_a_value_outside_its_set(self):
        self.insert_source_file()
        self.insert_communication()
        self.insert_identifier()

        for label, statement, bad_params, good_params in ENUM_CASES:
            with self.subTest(label):
                with self.assertRaises(sqlite3.IntegrityError, msg=label):
                    self.connection.execute(statement, bad_params)
                self.connection.execute(statement, good_params)


class DeletionTest(MigrationsTest):
    def setUp(self):
        super().setUp()
        apply_migrations(self.connection)

    def count(self, table):
        return self.connection.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

    def add_appearance(self, communication_id, source_file_id):
        self.connection.execute(
            "INSERT INTO appearance (communication_id, source_file_id,"
            " start_page, start_offset, end_page, end_offset, position)"
            " VALUES (?, ?, 1, 0, 1, 10, 0)",
            (communication_id, source_file_id),
        )

    def add_participant(self, communication_id, identifier_id):
        self.connection.execute(
            "INSERT INTO participant (communication_id, identifier_id, role)"
            " VALUES (?, ?, 'sender')",
            (communication_id, identifier_id),
        )

    def test_deleting_a_source_file_cascades_derived_rows_and_keeps_the_run_log(self):
        source_file_id = self.insert_source_file()
        page_id = self.insert_page(source_file_id)
        communication_id = self.insert_communication()
        identifier_id = self.insert_identifier()
        self.add_appearance(communication_id, source_file_id)
        self.add_participant(communication_id, identifier_id)
        passage_id = self.insert_passage(
            communication_id, page_id, "the battery pack inspection"
        )
        self.connection.execute(
            "INSERT INTO pipeline_run (source_file_id, step, version, status)"
            " VALUES (?, 'ocr', 'v1', 'succeeded')",
            (source_file_id,),
        )

        self.connection.execute(
            "DELETE FROM source_file WHERE id = ?", (source_file_id,)
        )

        self.assertEqual(self.count("page"), 0)
        self.assertEqual(self.count("appearance"), 0)
        self.assertEqual(self.count("passage"), 0)
        self.assertEqual(
            self.connection.execute(
                "SELECT source_file_id, status FROM pipeline_run"
            ).fetchall(),
            [(None, "succeeded")],
        )
        self.assertEqual(self.count("communication"), 1)
        self.assertEqual(self.count("participant"), 1)
        self.assertEqual(
            self.connection.execute(
                "SELECT rowid FROM passage_fts WHERE passage_fts MATCH ?",
                ("battery",),
            ).fetchall(),
            [],
        )
        self.assertIsNotNone(passage_id)

    def test_deleting_a_replied_to_communication_is_rejected(self):
        parent_id = self.insert_communication()
        reply_id = self.insert_communication()
        self.connection.execute(
            "UPDATE communication SET reply_to_id = ? WHERE id = ?",
            (parent_id, reply_id),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "DELETE FROM communication WHERE id = ?", (parent_id,)
            )
        self.assertEqual(
            self.connection.execute(
                "SELECT id FROM communication WHERE id = ?", (parent_id,)
            ).fetchone(),
            (parent_id,),
        )

    def test_deleting_an_identifier_in_use_is_rejected(self):
        communication_id = self.insert_communication()
        identifier_id = self.insert_identifier()
        self.add_participant(communication_id, identifier_id)
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "DELETE FROM identifier WHERE id = ?", (identifier_id,)
            )
        self.assertEqual(
            self.connection.execute(
                "SELECT id FROM identifier WHERE id = ?", (identifier_id,)
            ).fetchone(),
            (identifier_id,),
        )

    def test_deleting_a_communication_cascades_its_derived_rows(self):
        source_file_id = self.insert_source_file()
        page_id = self.insert_page(source_file_id)
        communication_id = self.insert_communication()
        identifier_id = self.insert_identifier()
        self.add_appearance(communication_id, source_file_id)
        self.add_participant(communication_id, identifier_id)
        self.insert_passage(communication_id, page_id, "the battery pack inspection")

        self.connection.execute(
            "DELETE FROM communication WHERE id = ?", (communication_id,)
        )

        self.assertEqual(self.count("appearance"), 0)
        self.assertEqual(self.count("participant"), 0)
        self.assertEqual(self.count("passage"), 0)
        self.assertEqual(self.count("page"), 1)
        self.assertEqual(self.count("identifier"), 1)


class UnknownConventionTest(MigrationsTest):
    def setUp(self):
        super().setUp()
        apply_migrations(self.connection)

    def test_an_unknown_sent_date_is_null_and_distinguishable_from_a_real_one(self):
        real_id = self.insert_communication(
            sent_at="2026-11-12T09:14:00-05:00", sent_at_precision="second"
        )
        unknown_id = self.insert_communication(
            sent_at=None, sent_at_precision="unknown"
        )

        rows = self.connection.execute(
            "SELECT id, sent_at, sent_at_precision FROM communication"
            " WHERE sent_at IS NULL"
        ).fetchall()
        self.assertEqual(rows, [(unknown_id, None, "unknown")])

        real = self.connection.execute(
            "SELECT sent_at, sent_at_precision FROM communication WHERE id = ?",
            (real_id,),
        ).fetchone()
        self.assertEqual(real, ("2026-11-12T09:14:00-05:00", "second"))

    def test_inconsistent_sent_at_and_precision_pairs_are_rejected(self):
        cases = [
            (None, "second"),
            (None, None),
            ("2026-11-12T09:14:00-05:00", "unknown"),
            ("2026-11-12T09:14:00-05:00", None),
            ("unknown", "second"),
            ("unknown", "unknown"),
            ("", "second"),
            ("   ", "day"),
            ("\t", "second"),
            ("unknown ", "second"),
            ("UNKNOWN", "second"),
        ]
        for sent_at, precision in cases:
            with self.subTest(sent_at=sent_at, precision=precision):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_communication(
                        sent_at=sent_at, sent_at_precision=precision
                    )


if __name__ == "__main__":
    unittest.main()
