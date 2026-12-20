"""Import cleared-folder files into R2 and D1 (P3-T3 through P4-T2).

Builds on P3-T1 (``ingest/fingerprint.py``), P3-T2
(``ingest/extract_text.py``), P4-T1 (``ingest/ocr.py``) and P4-T2
(``ingest/extract_details.py``): for every supported file in the cleared
folder it stores the original bytes in R2 under a content-addressed key
derived from the file's SHA-256, records one ``source_file`` row and one
``page`` row per extracted text unit, OCRs the scanned pages (the pages P3-T2
flags ``needs_ocr``) and records each OCR'd page's text and confidence, then
extracts each communication's kind, subject, sent date, time zone, document
date and Bates number into ``communication`` and the sender and recipients
into ``identifier`` and ``participant``, logging every processing step in
``pipeline_run``.

The import is idempotent and resumable:

* Idempotent - a second run over the same folder adds no duplicate
  ``source_file`` rows (the SHA-256 lookup plus the unique constraint), no
  duplicate R2 objects (the storage key is the SHA-256, so identical content
  always lands on the same key; two files with the same bytes - for example a
  genuine duplicate - share one row and one object), and no duplicate
  ``communication``, ``identifier`` or ``participant`` rows, because a file
  whose ``store_details`` step already succeeded is left untouched.
* Resumable - every step is written to ``pipeline_run`` as pending, running,
  succeeded or failed. An interrupted run leaves its incomplete steps behind;
  the next run continues each file from its first step that is not yet
  ``succeeded``, and every write is idempotent so redoing a step never
  corrupts or duplicates state.

The originals are only ever opened read-only (RULE-1). The module depends on
injected seams so the whole path runs offline in tests: a ``database`` with
``query(sql)`` and ``batch(statements)``, a ``storage`` with
``put_object(bucket, key, data)`` and ``object_exists(bucket, key)``, and an
``ocr_engine`` (``ingest/ocr.py``) with ``ocr_pages(pdf_bytes, page_numbers)``.
The CLI wires the real Cloudflare D1 client, the S3-compatible R2 client and
the OCRmyPDF engine; ``--fake-transport`` uses the in-memory seams below.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

_INGEST_DIR = Path(__file__).resolve().parent
if str(_INGEST_DIR) not in sys.path:
    sys.path.insert(0, str(_INGEST_DIR))
_SCRIPTS_DIR = _INGEST_DIR.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import extract_details  # noqa: E402  (local ingest module)
import extract_text  # noqa: E402  (local ingest module)
import fingerprint  # noqa: E402  (local ingest module)
import ocr  # noqa: E402  (local ingest module)

PIPELINE_VERSION = "p4-t2"

STEP_FINGERPRINT = "fingerprint"
STEP_EXTRACT_TEXT = "extract_text"
STEP_OCR = "ocr"
STEP_UPLOAD_OBJECT = "upload_object"
STEP_STORE_TEXT = "store_text"
STEP_STORE_DETAILS = "store_details"
STEPS = (
    STEP_FINGERPRINT,
    STEP_EXTRACT_TEXT,
    STEP_OCR,
    STEP_UPLOAD_OBJECT,
    STEP_STORE_TEXT,
    STEP_STORE_DETAILS,
)
_STEPS_AFTER_FINGERPRINT = (
    STEP_EXTRACT_TEXT,
    STEP_OCR,
    STEP_UPLOAD_OBJECT,
    STEP_STORE_TEXT,
    STEP_STORE_DETAILS,
)

_MIME_TYPES = {
    ".pdf": "application/pdf",
    ".eml": "message/rfc822",
    ".mbox": "application/mbox",
}


# --------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ImportResult:
    """One file fully imported this run (fresh or resumed)."""

    relative_path: str
    sha256: str
    source_file_id: int
    page_count: int
    resumed: bool


@dataclass(frozen=True)
class AlreadyImported:
    """One file whose content already has a complete ``source_file`` row."""

    relative_path: str
    sha256: str


@dataclass(frozen=True)
class ImportSkip:
    """One file deliberately skipped because P3-T2 does not extract its type."""

    relative_path: str
    reason: str


@dataclass(frozen=True)
class ImportFailure:
    """One file that could not be imported, with the reason."""

    relative_path: str
    error: str


@dataclass(frozen=True)
class ImportReport:
    """The outcome of one import pass over a cleared folder."""

    imported: tuple[ImportResult, ...] = ()
    already_imported: tuple[AlreadyImported, ...] = ()
    skipped: tuple[ImportSkip, ...] = ()
    failures: tuple[ImportFailure, ...] = ()


# --------------------------------------------------------------------------
# Offline seams (also used by ``--fake-transport``)
# --------------------------------------------------------------------------

class InMemoryDatabase:
    """Database seam backed by an in-memory SQLite connection.

    ``query`` and ``batch`` mirror what the Cloudflare D1 client exposes; the
    connection must already have the migrations applied.
    """

    def __init__(self, connection):
        self.connection = connection

    def query(self, sql):
        cursor = self.connection.execute(sql)
        if cursor.description is None:
            return []
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def batch(self, statements):
        rows = []
        with self.connection:
            for statement in statements:
                cursor = self.connection.execute(statement)
                if cursor.description is not None:
                    columns = [column[0] for column in cursor.description]
                    rows.extend(
                        dict(zip(columns, row)) for row in cursor.fetchall()
                    )
        return rows


class BoundDatabase:
    """Adapt a Cloudflare D1 client to the database seam for one database."""

    def __init__(self, client, database_id):
        self.client = client
        self.database_id = database_id

    def query(self, sql):
        return self.client.query_d1(self.database_id, sql)

    def batch(self, statements):
        return self.client.batch_d1(self.database_id, statements)


class InMemoryStorage:
    """Storage seam backed by an in-memory dict (offline tests and demo)."""

    def __init__(self):
        self.objects = {}
        self.put_calls = []

    def put_object(self, bucket, key, data):
        self.put_calls.append((bucket, key))
        self.objects[(bucket, key)] = bytes(data)

    def object_exists(self, bucket, key):
        return (bucket, key) in self.objects


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def storage_key_for(sha256: str) -> str:
    """Return the content-addressed R2 key for a fingerprint.

    The key is derived only from the content hash, so two files with the same
    bytes always share one object (no duplicate R2 objects), and re-uploading
    a file is a safe overwrite of its own key.
    """
    return f"files/{sha256}"


def default_cleared_folder() -> Path:
    """Return the repo's default cleared folder (the gitignored ``cleared/``)."""
    return Path(__file__).resolve().parent.parent / "cleared"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _sql_literal(value) -> str:
    """Quote ``value`` as a SQL string literal, escaping embedded quotes."""
    return "'" + str(value).replace("'", "''") + "'"


def _nullable_sql(value) -> str:
    """Return the SQL literal for ``value`` (``NULL`` when it is ``None``)."""
    return "NULL" if value is None else _sql_literal(value)


def _page_count(extraction) -> int:
    """Return the number of stored page rows one extraction contributes."""
    if extraction.format == "pdf":
        return len(extraction.pages)
    return len(extraction.messages)


def _needs_ocr_page_numbers(extraction) -> tuple[int, ...]:
    """Return the 1-based page numbers of one extraction that need OCR."""
    if extraction.format != "pdf":
        return ()
    return tuple(page.page_number for page in extraction.pages if page.needs_ocr)


def _ocr_extraction(extraction, ocr_engine, folder, relative_path):
    """OCR the pages of one extraction that need it; return the results.

    Returns a tuple of ``OcrResult`` for the ``needs_ocr`` pages, empty when
    none need OCR. Raises ``RuntimeError`` when a PDF has pages needing OCR
    but no engine is configured, so a scan is never silently stored without
    its text or confidence.
    """
    page_numbers = _needs_ocr_page_numbers(extraction)
    if not page_numbers:
        return ()
    if ocr_engine is None:
        raise RuntimeError("page(s) need OCR but no OCR engine is configured")
    pdf_bytes = (folder / relative_path).read_bytes()
    results = tuple(ocr_engine.ocr_pages(pdf_bytes, page_numbers))
    returned = [result.page_number for result in results]
    if len(returned) != len(set(returned)) or set(returned) != set(page_numbers):
        raise RuntimeError(
            f"OCR engine returned results for pages {returned}, "
            f"but pages {list(page_numbers)} were requested"
        )
    return results


def _pages_from_extraction(extraction, ocr_results):
    """Return ``((page_number, text, ocr_confidence), ...)`` for storage.

    PDF pages flagged ``needs_ocr`` take their text and confidence from
    ``ocr_results`` (keyed by page number); every other page stores its
    extracted text with a ``NULL`` confidence, meaning it was not OCR'd.
    """
    if extraction.format == "pdf":
        ocr_by_page = {}
        for result in ocr_results:
            if result.page_number in ocr_by_page:
                raise RuntimeError(
                    f"OCR returned more than one result for page "
                    f"{result.page_number}"
                )
            ocr_by_page[result.page_number] = result
        expected = {
            page.page_number for page in extraction.pages if page.needs_ocr
        }
        missing = expected - set(ocr_by_page)
        if missing:
            raise RuntimeError(
                f"OCR returned no result for needed page(s) {sorted(missing)}"
            )
        unexpected = set(ocr_by_page) - expected
        if unexpected:
            raise RuntimeError(
                f"OCR returned results for page(s) {sorted(unexpected)} "
                "that did not need OCR"
            )
        return tuple(
            (
                page.page_number,
                ocr_by_page[page.page_number].text,
                ocr_by_page[page.page_number].confidence,
            )
            if page.needs_ocr
            else (page.page_number, page.text, None)
            for page in extraction.pages
        )
    return tuple(
        (message.message_index, message.text, None)
        for message in extraction.messages
    )


# --------------------------------------------------------------------------
# Database writes
# --------------------------------------------------------------------------

def _create_source_file(database, sha256, filename, mime_type, storage_key,
                        page_count, imported_at):
    """Insert the ``source_file`` row if missing; return its id.

    ``ON CONFLICT DO NOTHING`` makes a resumed run safe: if an earlier run
    created the row but was interrupted before marking the fingerprint step
    succeeded, the insert is a no-op and the existing id is returned.
    """
    database.query(
        "INSERT INTO source_file "
        "(sha256, filename, mime_type, storage_key, page_count, imported_at) "
        f"VALUES ({_sql_literal(sha256)}, {_sql_literal(filename)}, "
        f"{_sql_literal(mime_type)}, {_sql_literal(storage_key)}, "
        f"{page_count}, {_sql_literal(imported_at)}) "
        "ON CONFLICT(sha256) DO NOTHING"
    )
    rows = database.query(
        "SELECT id FROM source_file WHERE sha256 = " + _sql_literal(sha256)
    )
    return rows[0]["id"]


def _insert_pending_rows(database, source_file_id, steps, version):
    """Mark the remaining steps ``pending`` once a file's row exists."""
    database.batch(
        [
            "INSERT INTO pipeline_run "
            "(source_file_id, step, version, status, error) "
            f"VALUES ({source_file_id}, {_sql_literal(step)}, "
            f"{_sql_literal(version)}, 'pending', NULL)"
            for step in steps
        ]
    )


def _record_step(database, source_file_id, step, status, version, error):
    """Append one ``pipeline_run`` row for a step transition."""
    error_literal = "NULL" if error is None else _sql_literal(error)
    database.query(
        "INSERT INTO pipeline_run "
        "(source_file_id, step, version, status, error) "
        f"VALUES ({source_file_id}, {_sql_literal(step)}, "
        f"{_sql_literal(version)}, {_sql_literal(status)}, {error_literal})"
    )


def _confidence_sql(confidence) -> str:
    """Return the SQL literal for an ``ocr_confidence`` (``NULL`` or a REAL)."""
    if confidence is None:
        return "NULL"
    return str(float(confidence))


def _store_pages(database, source_file_id, pages):
    """Insert or refresh every page's text and OCR confidence.

    The conflict target is ``(source_file_id, page_number)``. A fresh import
    inserts each row; a rerun that OCRs a previously stored scanned page
    updates it with the recognized text and confidence instead of leaving the
    pre-OCR empty text in place.
    """
    statements = [
        "INSERT INTO page (source_file_id, page_number, text, ocr_confidence) "
        f"VALUES ({source_file_id}, {page_number}, {_sql_literal(text)}, "
        f"{_confidence_sql(confidence)}) "
        "ON CONFLICT(source_file_id, page_number) DO UPDATE SET "
        "text = excluded.text, ocr_confidence = excluded.ocr_confidence"
        for page_number, text, confidence in pages
    ]
    if statements:
        database.batch(statements)


def _latest_step_statuses(database, source_file_id):
    """Return the latest status per step for one ``source_file``.

    ``pipeline_run`` is append-only, so a step may have several rows (pending,
    running, then succeeded or failed); the highest id wins.
    """
    rows = database.query(
        "SELECT step, status FROM pipeline_run WHERE source_file_id = "
        f"{source_file_id} ORDER BY id"
    )
    statuses = {}
    for row in rows:
        statuses[row["step"]] = row["status"]
    return statuses


# --------------------------------------------------------------------------
# P4-T2 detail writes (communication, identifier, participant)
# --------------------------------------------------------------------------

def _identifier_statement(type_, value):
    """Return an idempotent insert of one identifier into its table."""
    return (
        "INSERT INTO identifier (type, value) VALUES ("
        + _sql_literal(type_) + ", " + _sql_literal(value) + ")"
        " ON CONFLICT DO NOTHING"
    )


def _participant_statements(details, communication_id_sql):
    """Return identifier and participant inserts for one communication.

    The ``From`` party is both author and sender; each To/Cc/Bcc recipient gets
    its own role. An unknown party (for example a document with no sender) is
    simply absent, never a placeholder identifier (RULE-3).
    """
    roles = []
    if details.sender is not None:
        roles.append(("email", details.sender, "author"))
        roles.append(("email", details.sender, "sender"))
    for address in details.to:
        roles.append(("email", address, "to"))
    for address in details.cc:
        roles.append(("email", address, "cc"))
    for address in details.bcc:
        roles.append(("email", address, "bcc"))

    statements = []
    for type_, value, role in roles:
        statements.append(_identifier_statement(type_, value))
        normalized_value = (
            "lower(trim(" + _sql_literal(value)
            + ", ' ' || char(9) || char(10) || char(13)))"
        )
        if type_ == "phone":
            identifier_key = (
                "ltrim(replace(replace(replace(replace("
                + normalized_value + ", ' ', ''), '-', ''), '(', ''), ')', ''), '+')"
            )
            stored_key = (
                "ltrim(replace(replace(replace(replace("
                "lower(trim(value, ' ' || char(9) || char(10) || char(13))), "
                "' ', ''), '-', ''), '(', ''), ')', ''), '+')"
            )
        else:
            identifier_key = normalized_value
            stored_key = (
                "lower(trim(value, ' ' || char(9) || char(10) "
                "|| char(13)))"
            )
        statements.append(
            "INSERT INTO participant (communication_id, identifier_id, role) "
            "VALUES ("
            + communication_id_sql + ", "
            + "(SELECT id FROM identifier WHERE type = "
            + _sql_literal(type_) + " AND " + stored_key + " = "
            + identifier_key + "), "
            + _sql_literal(role) + ") ON CONFLICT DO NOTHING"
        )
    return statements


def _store_details(database, source_file_id):
    """Create communication, identifier and participant rows for one file.

    Reads the file's stored page text (already OCR'd where needed) and parses
    each page with ``ingest/extract_details.py``. Each email page becomes one
    communication placed at its page; a non-email document page becomes a
    ``letter`` communication carrying only its document date and Bates number.

    Each page's rows are written in one atomic batch, so a failed write leaves
    no partial communication, appearance or participant set behind. A page
    whose appearance already exists is reconciled by inserting any missing
    participant rows instead of being skipped wholesale.
    """
    pages = database.query(
        "SELECT page_number, text FROM page WHERE source_file_id = "
        f"{source_file_id} ORDER BY page_number"
    )
    for page in pages:
        page_number = page["page_number"]
        details = extract_details.parse_details(page["text"])
        if details is None:
            continue
        existing = database.query(
            "SELECT communication_id FROM appearance WHERE source_file_id = "
            f"{source_file_id} AND position = {page_number} ORDER BY id LIMIT 1"
        )
        if existing:
            communication_id = existing[0]["communication_id"]
            statements = _participant_statements(details, str(communication_id))
            if statements:
                database.batch(statements)
            continue
        statements = [
            "INSERT INTO communication (kind, subject, sent_at, "
            "sent_at_precision, time_zone, document_date, bates_number) "
            "VALUES ("
            + _sql_literal(details.kind) + ", "
            + _nullable_sql(details.subject) + ", "
            + _nullable_sql(details.sent_at) + ", "
            + _sql_literal(details.sent_at_precision) + ", "
            + _nullable_sql(details.time_zone) + ", "
            + _nullable_sql(details.document_date) + ", "
            + _nullable_sql(details.bates_number) + ")",
            "INSERT INTO appearance (communication_id, source_file_id, "
            "start_page, start_offset, end_page, end_offset, position, "
            "is_quoted) VALUES ("
            "last_insert_rowid(), "
            f"{source_file_id}, {page_number}, 0, {page_number}, "
            f"{len(page['text'])}, {page_number}, 0)",
        ]
        communication_id_sql = (
            "(SELECT communication_id FROM appearance WHERE source_file_id = "
            f"{source_file_id} AND position = {page_number} "
            "ORDER BY id DESC LIMIT 1)"
        )
        statements.extend(_participant_statements(details, communication_id_sql))
        database.batch(statements)


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------

def _import_one(cleared_folder, relative_path, sha256, extraction, database,
                storage, bucket_name, clock, version, ocr_engine):
    """Import one fingerprinted, extracted file; return a result object.

    The source file row is created by the fingerprint step; later steps are
    marked pending at that point. A step whose latest recorded status is
    ``succeeded`` is skipped on a resumed run; anything else (pending, running,
    failed) is redone, and each write is idempotent. Scanned pages are OCR'd
    by the ``ocr`` step before their text and confidence are stored.
    """
    page_count = _page_count(extraction)
    suffix = Path(relative_path).suffix.lower()
    mime_type = _MIME_TYPES.get(suffix, "application/octet-stream")
    storage_key = storage_key_for(sha256)
    imported_at = clock().strftime("%Y-%m-%dT%H:%M:%SZ")

    rows = database.query(
        "SELECT id FROM source_file WHERE sha256 = " + _sql_literal(sha256)
    )
    source_file_id = rows[0]["id"] if rows else None

    needs_ocr = bool(_needs_ocr_page_numbers(extraction))
    resumed = False
    statuses = {}
    if source_file_id is not None:
        statuses = _latest_step_statuses(database, source_file_id)
        store_text_succeeded = statuses.get(STEP_STORE_TEXT) == "succeeded"
        store_details_succeeded = statuses.get(STEP_STORE_DETAILS) == "succeeded"
        ocr_succeeded = statuses.get(STEP_OCR) == "succeeded"
        if (
            store_text_succeeded
            and store_details_succeeded
            and (not needs_ocr or ocr_succeeded)
        ):
            return AlreadyImported(relative_path, sha256)
        resumed = True

    ocr_results = None
    for step in STEPS:
        if statuses.get(step) == "succeeded":
            # A page stored before the OCR step existed has stale text for its
            # scanned pages; redo store_text once OCR has (re)run so the
            # recognized text and confidence replace the empty placeholder.
            stale_store_text = (
                step == STEP_STORE_TEXT
                and needs_ocr
                and statuses.get(STEP_OCR) != "succeeded"
            )
            if not stale_store_text:
                continue
        try:
            if step == STEP_FINGERPRINT and source_file_id is None:
                source_file_id = _create_source_file(
                    database, sha256, relative_path, mime_type, storage_key,
                    page_count, imported_at,
                )
                _insert_pending_rows(
                    database, source_file_id, _STEPS_AFTER_FINGERPRINT, version
                )
            _record_step(database, source_file_id, step, "running", version, None)
            if step == STEP_UPLOAD_OBJECT:
                data = (cleared_folder / relative_path).read_bytes()
                actual_sha256 = hashlib.sha256(data).hexdigest()
                if actual_sha256 != sha256:
                    raise ValueError(
                        "file content changed after fingerprint: "
                        f"expected {sha256}, got {actual_sha256}"
                    )
                if not storage.object_exists(bucket_name, storage_key):
                    storage.put_object(bucket_name, storage_key, data)
            elif step == STEP_OCR:
                ocr_results = _ocr_extraction(
                    extraction, ocr_engine, cleared_folder, relative_path
                )
            elif step == STEP_STORE_TEXT:
                if ocr_results is None:
                    ocr_results = _ocr_extraction(
                        extraction, ocr_engine, cleared_folder, relative_path
                    )
                _store_pages(
                    database,
                    source_file_id,
                    _pages_from_extraction(extraction, ocr_results),
                )
            elif step == STEP_STORE_DETAILS:
                _store_details(database, source_file_id)
            # fingerprint and extract_text have no further work here: the
            # fingerprint was computed above and extract_text's output is
            # stored by store_text.
            _record_step(database, source_file_id, step, "succeeded", version, None)
        except Exception as exc:  # noqa: BLE001 - record and continue others
            if source_file_id is not None:
                try:
                    _record_step(
                        database, source_file_id, step, "failed", version, str(exc)
                    )
                except Exception:  # noqa: BLE001 - keep isolating other files
                    pass
            return ImportFailure(
                relative_path,
                f"{step}: {exc.__class__.__name__}: {exc}",
            )

    return ImportResult(relative_path, sha256, source_file_id, page_count, resumed)


def import_cleared_folder(cleared_folder, database, storage, bucket_name, *,
                          clock=None, version=PIPELINE_VERSION,
                          ocr_engine=None) -> ImportReport:
    """Upload every supported cleared-folder file, its text and OCR.

    Fingerprints and extractions are gathered first (both read-only), then each
    file is imported in deterministic lexicographic order. Scanned PDF pages
    are OCR'd through ``ocr_engine`` (when configured) and stored with their
    text and confidence; a scan with no engine configured is reported as a
    failure rather than silently stored blank. One file's failure never
    discards the work for the others. Returns a report of imported,
    already-imported, skipped and failed files; the folder and its files are
    never modified.
    """
    folder = Path(cleared_folder)
    clock = clock if clock is not None else _utc_now

    fingerprints, fingerprint_failures = (
        fingerprint.fingerprint_folder_with_errors(folder)
    )
    extractions, extract_failures, extract_skips = (
        extract_text.extract_folder_with_errors(folder)
    )

    by_fingerprint = {f.relative_path: f for f in fingerprints}
    by_fingerprint_failure = {f.relative_path: f for f in fingerprint_failures}
    by_extraction = {e.relative_path: e for e in extractions}
    by_extract_failure = {f.relative_path: f for f in extract_failures}
    by_skip = {s.relative_path: s for s in extract_skips}

    paths = sorted(
        set(by_fingerprint)
        | set(by_fingerprint_failure)
        | set(by_extraction)
        | set(by_extract_failure)
        | set(by_skip)
    )

    imported: list[ImportResult] = []
    already_imported: list[AlreadyImported] = []
    skipped: list[ImportSkip] = []
    failures: list[ImportFailure] = []

    for relative_path in paths:
        if relative_path in by_fingerprint_failure:
            failure = by_fingerprint_failure[relative_path]
            failures.append(
                ImportFailure(relative_path, f"could not read: {failure.error}")
            )
            continue
        if relative_path in by_extract_failure:
            failure = by_extract_failure[relative_path]
            failures.append(
                ImportFailure(relative_path, f"could not extract: {failure.error}")
            )
            continue
        if relative_path in by_skip:
            skipped.append(ImportSkip(relative_path, by_skip[relative_path].reason))
            continue
        fingerprint_result = by_fingerprint.get(relative_path)
        extraction = by_extraction.get(relative_path)
        if fingerprint_result is None or extraction is None:
            failures.append(
                ImportFailure(
                    relative_path,
                    "file was not fingerprinted and extracted consistently",
                )
            )
            continue

        try:
            outcome = _import_one(
                folder, relative_path, fingerprint_result.sha256, extraction,
                database, storage, bucket_name, clock, version, ocr_engine,
            )
        except Exception as exc:  # noqa: BLE001 - one file never aborts others
            outcome = ImportFailure(
                relative_path, f"import: {exc.__class__.__name__}: {exc}"
            )
        if isinstance(outcome, ImportResult):
            imported.append(outcome)
        elif isinstance(outcome, AlreadyImported):
            already_imported.append(outcome)
        else:
            failures.append(outcome)

    return ImportReport(
        tuple(imported),
        tuple(already_imported),
        tuple(skipped),
        tuple(failures),
    )


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def _print_report(report: ImportReport, out, err) -> int:
    """Print one human-readable line per file plus a summary; return status."""
    for result in report.imported:
        tag = "resumed" if result.resumed else "imported"
        print(
            f"{tag} {result.relative_path} "
            f"(sha256={result.sha256}, pages={result.page_count})",
            file=out,
        )
    for item in report.already_imported:
        print(
            f"already imported {item.relative_path} (sha256={item.sha256})",
            file=out,
        )
    for skip in report.skipped:
        print(f"skipped {skip.relative_path}: {skip.reason}", file=err)
    for failure in report.failures:
        print(f"failed {failure.relative_path}: {failure.error}", file=err)

    print(
        f"imported {len(report.imported)}, "
        f"already imported {len(report.already_imported)}, "
        f"skipped {len(report.skipped)}, "
        f"failed {len(report.failures)}",
        file=out,
    )
    return 1 if report.failures else 0


def _fake_database_with_migrations(migrations_dir):
    """Return an ``InMemoryDatabase`` with every migration applied."""
    import setup as setup_module  # local scripts module

    connection = sqlite3.connect(":memory:")
    connection.isolation_level = None
    connection.execute("PRAGMA foreign_keys = ON")
    database = InMemoryDatabase(connection)
    runner = setup_module.MigrationRunner(
        migrations_dir, database.query, database.batch
    )
    runner.apply()
    return database


def main(argv=None) -> int:
    """Run the upload step from the command line."""
    parser = argparse.ArgumentParser(
        description=(
            "Import cleared-folder files into R2 and their text and details "
            "into D1 (P3-T3 through P4-T2)."
        ),
    )
    parser.add_argument(
        "--cleared-folder",
        type=Path,
        default=default_cleared_folder(),
        help="folder to import (default: the repo's gitignored cleared/ folder)",
    )
    parser.add_argument(
        "--config",
        default="config/setup.conf",
        help="path to the configuration file (default: config/setup.conf)",
    )
    parser.add_argument(
        "--fake-transport",
        action="store_true",
        help=(
            "use in-memory database and storage seams (offline demonstration "
            "and tests; never touches the network)"
        ),
    )
    args = parser.parse_args(argv)
    import s3_storage  # local scripts module
    import setup as setup_module  # local scripts module

    secrets = []
    try:
        if args.fake_transport:
            config = setup_module.load_config(
                args.config, allow_blank_account_id=True
            )
            database = _fake_database_with_migrations(config.migrations_dir)
            storage = InMemoryStorage()
            report = import_cleared_folder(
                args.cleared_folder, database, storage, config.r2_bucket_name,
                ocr_engine=ocr.FakeOcrEngine(),
            )
            return _print_report(report, sys.stdout, sys.stderr)

        config = setup_module.load_config(
            args.config, allow_blank_account_id=True
        )
        if config.transport == "wrangler":
            print(
                "error: the upload step uses the S3-compatible REST path; set "
                "transport = rest in the config and provide R2 access-key "
                "credentials",
                file=sys.stderr,
            )
            return 1
        if not config.account_id:
            print(
                "error: account_id is required for the upload step",
                file=sys.stderr,
            )
            return 1

        token = setup_module.resolve_token(config, os.environ)
        secrets.append(token)
        client = setup_module.build_client(config, token)
        databases = client.list_d1_databases()
        database = setup_module._find_by_name(databases, config.database_name)
        if database is None:
            print(
                f"error: D1 database {config.database_name!r} not found; "
                "run scripts/setup.py first",
                file=sys.stderr,
            )
            return 1
        database_id = setup_module._database_id(database)

        access_key_id = os.environ.get("R2_ACCESS_KEY_ID", "").strip()
        secret_access_key = os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
        if not access_key_id or not secret_access_key:
            print(
                "error: R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY must be set "
                "for the S3-compatible upload path (never put them in the "
                "config file)",
                file=sys.stderr,
            )
            return 1
        secrets.extend((access_key_id, secret_access_key))

        storage = s3_storage.S3Storage(
            config.account_id, access_key_id, secret_access_key
        )
        report = import_cleared_folder(
            args.cleared_folder, BoundDatabase(client, database_id), storage,
            config.r2_bucket_name, ocr_engine=ocr.OcrmypdfOcrEngine(),
        )
        return _print_report(report, sys.stdout, sys.stderr)
    except setup_module.ConfigError as exc:
        print(
            f"configuration error: {setup_module._redact(str(exc), secrets)}",
            file=sys.stderr,
        )
        return 1
    except NotADirectoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (
        setup_module.cloudflare.CloudflareError,
        s3_storage.S3Error,
    ) as exc:
        print(
            f"error: {exc.__class__.__name__}: "
            f"{setup_module._redact(str(exc), secrets)}",
            file=sys.stderr,
        )
        return 1
    except Exception as exc:  # defensive: never leak a stack trace to the owner
        print(
            f"error: {exc.__class__.__name__}: "
            f"{setup_module._redact(str(exc), secrets)}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
