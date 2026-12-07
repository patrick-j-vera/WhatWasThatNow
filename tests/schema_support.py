"""Shared helpers for the P2-T3 schema constraint suite.

Builds a throwaway SQLite database from the real migrations in
``db/migrations/`` and inserts fixture rows so tests do not repeat the same
SQL over and over. Standard library only (``sqlite3``, ``tempfile``,
``pathlib``): no network, no Cloudflare dependency, and nothing is written
inside the repository tree.
"""

import sqlite3
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"

# A lower-case, 64-character hex string: a valid fingerprint for fixtures.
VALID_SHA256 = "a" * 64


def migration_files():
    """Return the migration files in apply order."""
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def apply_migrations(connection, directory=None):
    """Apply unapplied migrations and return the versions applied this pass.

    Mirrors what the real setup script (P2-T2) will do: a recorded version is
    never applied twice, which makes reapplication a no-op.
    """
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


class FixtureDatabase:
    """A migrated, throwaway database with fixture insert helpers.

    Each test builds its own instance, so tests are independent and
    order-free. The SQLite file lives in a ``tempfile.TemporaryDirectory``
    outside the repository tree.
    """

    def __init__(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmpdir.name) / "schema.sqlite"
        self.connection = sqlite3.connect(db_path)
        self.connection.execute("PRAGMA foreign_keys = ON")
        apply_migrations(self.connection)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def close(self):
        self.connection.close()
        self.tmpdir.cleanup()

    def count(self, table):
        return self.connection.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

    def insert_source_file(self, sha256=None, filename=None):
        cursor = self.connection.execute(
            "INSERT INTO source_file (sha256, filename, mime_type, storage_key,"
            " page_count, imported_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                VALID_SHA256 if sha256 is None else sha256,
                "invented.pdf" if filename is None else filename,
                "application/pdf",
                "store/invented.pdf",
                1,
                "2026-11-12T09:00:00Z",
            ),
        )
        return cursor.lastrowid

    def insert_page(self, source_file_id, page_number=1, text=None,
                    ocr_confidence=0.99):
        cursor = self.connection.execute(
            "INSERT INTO page (source_file_id, page_number, text, ocr_confidence)"
            " VALUES (?, ?, ?, ?)",
            (
                source_file_id,
                page_number,
                "invented page text" if text is None else text,
                ocr_confidence,
            ),
        )
        return cursor.lastrowid

    def insert_communication(self, kind="email", sent_at="2026-03-10T09:00:00-05:00",
                             sent_at_precision="second", time_zone=None,
                             document_date=None):
        cursor = self.connection.execute(
            "INSERT INTO communication (kind, sent_at, sent_at_precision,"
            " time_zone, document_date) VALUES (?, ?, ?, ?, ?)",
            (kind, sent_at, sent_at_precision, time_zone, document_date),
        )
        return cursor.lastrowid

    def insert_identifier(self, type_="email", value="someone@example.com",
                          is_shared=0):
        cursor = self.connection.execute(
            "INSERT INTO identifier (type, value, is_shared) VALUES (?, ?, ?)",
            (type_, value, is_shared),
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

    def insert_participant(self, communication_id, identifier_id, role="sender"):
        self.connection.execute(
            "INSERT INTO participant (communication_id, identifier_id, role)"
            " VALUES (?, ?, ?)",
            (communication_id, identifier_id, role),
        )

    def insert_passage(self, communication_id, page_id, text="invented passage"):
        cursor = self.connection.execute(
            "INSERT INTO passage (communication_id, page_id, text) VALUES (?, ?, ?)",
            (communication_id, page_id, text),
        )
        return cursor.lastrowid

    def insert_pipeline_run(self, source_file_id, step="ocr", version="v1",
                            status="succeeded", error=None):
        cursor = self.connection.execute(
            "INSERT INTO pipeline_run (source_file_id, step, version, status,"
            " error) VALUES (?, ?, ?, ?, ?)",
            (source_file_id, step, version, status, error),
        )
        return cursor.lastrowid
