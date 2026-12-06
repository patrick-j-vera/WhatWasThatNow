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
        "communication_id", "source_file_id", "start_page", "start_offset",
        "end_page", "end_offset", "position", "is_quoted",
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

# Enumerated columns whose CHECK must reject values outside the documented set.
CHECK_CASES = [
    ("communication", "kind", "postcard"),
    ("participant", "role", "bystander"),
    ("identifier", "type", "username"),
    ("pipeline_run", "status", "exploded"),
    ("communication", "sent_at_precision", "fortnight"),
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
        sha256 = sha256 or "a" * 64
        filename = filename or "sample.pdf"
        cursor = self.connection.execute(
            "INSERT INTO source_file (sha256, filename, mime_type, storage_key,"
            " page_count, imported_at) VALUES (?, ?, ?, ?, ?, ?)",
            (sha256, filename, "application/pdf", "store/sample.pdf", 1,
             "2026-11-12T09:00:00Z"),
        )
        return cursor.lastrowid

    def insert_page(self, source_file_id):
        cursor = self.connection.execute(
            "INSERT INTO page (source_file_id, page_number, text, ocr_confidence)"
            " VALUES (?, ?, ?, ?)",
            (source_file_id, 1, "page text", 0.99),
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

    def test_passage_fts_is_a_fts5_virtual_table(self):
        row = self.connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table'"
            " AND name = 'passage_fts'"
        ).fetchone()
        self.assertIsNotNone(row, "passage_fts virtual table is missing")
        self.assertIn("fts5", row[0])

    def test_foreign_keys_report_enabled(self):
        self.assertEqual(
            self.connection.execute("PRAGMA foreign_keys").fetchone()[0], 1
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

    def test_each_enumerated_check_rejects_a_value_outside_its_set(self):
        source_file_id = self.insert_source_file()
        page_id = self.insert_page(source_file_id)
        communication_id = self.insert_communication()
        identifier_id = self.insert_identifier()

        # Values outside the documented sets must each be rejected.
        for table, column, bad_value in CHECK_CASES:
            if table == "communication":
                statement = (
                    f"INSERT INTO communication (kind, {column}) VALUES (?, ?)"
                    if column == "sent_at_precision"
                    else f"INSERT INTO communication ({column}) VALUES (?)"
                )
                params = (("email", bad_value) if column == "sent_at_precision"
                          else (bad_value,))
            elif table == "participant":
                statement = (
                    "INSERT INTO participant (communication_id, identifier_id, role)"
                    " VALUES (?, ?, ?)"
                )
                params = (communication_id, identifier_id, bad_value)
            elif table == "identifier":
                statement = "INSERT INTO identifier (type, value, is_shared) VALUES (?, ?, 0)"
                params = (bad_value, "x@example.com")
            elif table == "pipeline_run":
                statement = (
                    "INSERT INTO pipeline_run"
                    " (source_file_id, step, version, status) VALUES (?, 'step', 'v1', ?)"
                )
                params = (source_file_id, bad_value)
            else:  # pragma: no cover - CHECK_CASES is closed above
                continue
            with self.assertRaises(sqlite3.IntegrityError, msg=f"{table}.{column}"):
                self.connection.execute(statement, params)

        # The values are still accepted when they belong to the documented set.
        for table, column, good_value in [
            ("communication", "kind", "call"),
            ("participant", "role", "attendee"),
            ("identifier", "type", "speaker label"),
            ("pipeline_run", "status", "succeeded"),
            ("communication", "sent_at_precision", "month"),
        ]:
            if table == "communication":
                statement = (
                    f"INSERT INTO communication (kind, {column}) VALUES (?, ?)"
                    if column == "sent_at_precision"
                    else f"INSERT INTO communication ({column}) VALUES (?)"
                )
                params = (("email", good_value) if column == "sent_at_precision"
                          else (good_value,))
            elif table == "participant":
                statement = (
                    "INSERT INTO participant (communication_id, identifier_id, role)"
                    " VALUES (?, ?, ?)"
                )
                params = (communication_id, identifier_id, good_value)
            elif table == "identifier":
                statement = "INSERT INTO identifier (type, value, is_shared) VALUES (?, ?, 0)"
                params = (good_value, "y@example.com")
            elif table == "pipeline_run":
                statement = (
                    "INSERT INTO pipeline_run"
                    " (source_file_id, step, version, status) VALUES (?, 'step', 'v1', ?)"
                )
                params = (source_file_id, good_value)
            else:  # pragma: no cover
                continue
            self.connection.execute(statement, params)


class UnknownConventionTest(MigrationsTest):
    def setUp(self):
        super().setUp()
        apply_migrations(self.connection)

    def test_an_unknown_sent_date_is_distinguishable_from_a_real_one(self):
        real_id = self.insert_communication(
            sent_at="2026-11-12T09:14:00-05:00", sent_at_precision="second"
        )
        unknown_id = self.insert_communication(
            sent_at="unknown", sent_at_precision="unknown"
        )

        rows = self.connection.execute(
            "SELECT id, sent_at, sent_at_precision FROM communication"
            " WHERE sent_at = 'unknown'"
        ).fetchall()
        self.assertEqual(rows, [(unknown_id, "unknown", "unknown")])

        real = self.connection.execute(
            "SELECT sent_at, sent_at_precision FROM communication WHERE id = ?",
            (real_id,),
        ).fetchone()
        self.assertEqual(real, ("2026-11-12T09:14:00-05:00", "second"))
        self.assertNotEqual(real[0], "unknown")


if __name__ == "__main__":
    unittest.main()
