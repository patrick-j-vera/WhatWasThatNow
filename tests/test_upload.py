"""Tests for P3-T3 upload (files to R2, text to D1, steps to pipeline_run).

The engine in ``ingest/upload.py`` is exercised two ways:

* Focused unit tests drive it through the in-memory database and storage seams
  in the module, with invented fixtures in temporary directories, so each test
  is independent and never touches a real document.
* Integration tests import the committed invented corpus under
  ``data/sample/`` through the real S3-compatible client from
  ``scripts/s3_storage.py`` behind an in-memory fake transport, proving the
  phase's "Done when" gates - the sample imports, a second run adds no
  duplicates, an interrupted run resumes, and the originals are never
  modified - with no network and no shared mutable state.
"""

import datetime
import hashlib
import importlib.util
import sys
import urllib.parse
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE = REPO_ROOT / "data" / "sample"
BUCKET = "whatwasthatnow-files"
FIXED_NOW = datetime.datetime(
    2026, 12, 5, 12, 0, 0, tzinfo=datetime.timezone.utc
)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


upload = _load("upload", REPO_ROOT / "ingest" / "upload.py")
s3_storage = _load("s3_storage", REPO_ROOT / "scripts" / "s3_storage.py")

sys.path.insert(0, str(REPO_ROOT / "tests"))
from schema_support import FixtureDatabase  # noqa: E402


# --------------------------------------------------------------------------
# Fixtures and fakes
# --------------------------------------------------------------------------

@pytest.fixture
def database():
    with FixtureDatabase() as db:
        yield upload.InMemoryDatabase(db.connection)


class FakeS3Transport:
    """An in-memory S3 endpoint behind the ``request`` seam."""

    def __init__(self):
        self.objects = {}  # (bucket, key) -> bytes
        self.requests = []  # (method, url, headers, body)

    def request(self, method, url, headers, body):
        self.requests.append((method, url, dict(headers), body))
        path = urllib.parse.urlsplit(url).path.lstrip("/")
        parts = path.split("/", 1)
        bucket = parts[0] if parts else ""
        key = parts[1] if len(parts) > 1 else ""
        if method == "PUT":
            self.objects[(bucket, key)] = bytes(body or b"")
            return 200, b""
        if method == "HEAD":
            return (200, b"") if (bucket, key) in self.objects else (404, b"")
        return 405, b""

    def put_count(self):
        return sum(1 for r in self.requests if r[0] == "PUT")


class FlakyS3Transport(FakeS3Transport):
    """A fake S3 transport that fails one PUT, then lets the next run succeed."""

    def __init__(self, fail_on_key):
        super().__init__()
        self.fail_on_key = fail_on_key
        self.failed = False

    def request(self, method, url, headers, body):
        if method == "PUT" and url.endswith("/" + self.fail_on_key):
            if not self.failed:
                self.failed = True
                raise OSError("simulated upload failure")
        return super().request(method, url, headers, body)


def make_s3_storage(transport):
    return s3_storage.S3Storage(
        "0123456789abcdef0123456789abcdef",
        "AKIDEXAMPLE",
        "secret-example",
        transport=transport,
        now=lambda: FIXED_NOW,
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _snapshot(directory: Path) -> dict:
    return {
        p.relative_to(directory).as_posix(): p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def _count(db, table):
    return db.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


EML = (
    b"From: Priya Nandakumar <priya.nandakumar@example.com>\n"
    b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
    b"Subject: Launch note\n"
    b"Date: Mon, 14 Dec 2026 09:30:00 -0500\n"
    b"\n"
    b"The launch review is Friday.\n"
)

MBOX = (
    b"From priya.nandakumar@example.com Mon Dec 14 09:30:00 2026\n"
    + EML
    + b"\n"
    b"From mara.chen-fernandez@example.com Mon Dec 14 10:15:00 2026\n"
    b"From: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
    b"To: Priya Nandakumar <priya.nandakumar@example.com>\n"
    b"Subject: Re: Launch note\n"
    b"Date: Mon, 14 Dec 2026 10:15:00 -0500\n"
    b"\n"
    b"Confirmed.\n"
)


def _import(folder, database, storage, ocr_engine=None):
    return upload.import_cleared_folder(
        folder, database, storage, BUCKET, clock=lambda: FIXED_NOW,
        ocr_engine=ocr_engine,
    )


class RecordingOcrEngine:
    """Deterministic OCR engine that records requests and returns fixed text."""

    def __init__(self, text="OCR'd scanned page", confidence=0.91):
        self.text = text
        self.confidence = confidence
        self.calls = []  # one entry per ocr_pages call: the page numbers asked

    def ocr_pages(self, pdf_bytes, page_numbers):
        self.calls.append(list(page_numbers))
        return tuple(
            upload.ocr.OcrResult(page_number, self.text, self.confidence)
            for page_number in page_numbers
        )


# --------------------------------------------------------------------------
# Focused unit tests (in-memory seams)
# --------------------------------------------------------------------------

def test_second_run_adds_no_duplicate_rows_or_objects(tmp_path, database):
    _write(tmp_path / "a.eml", EML)
    _write(tmp_path / "b.eml", EML.replace(b"Friday", b"Tuesday"))

    storage = upload.InMemoryStorage()
    first = _import(tmp_path, database, storage)
    assert len(first.imported) == 2
    assert len(first.failures) == 0
    assert _count(database, "source_file") == 2
    assert _count(database, "page") == 2

    second = _import(tmp_path, database, storage)
    assert len(second.imported) == 0
    assert len(second.already_imported) == 2
    assert _count(database, "source_file") == 2
    assert _count(database, "page") == 2
    assert len(storage.objects) == 2
    assert len(storage.put_calls) == 2  # the second run made no new PUTs


def test_identical_files_share_one_row_and_one_object(tmp_path, database):
    _write(tmp_path / "copy-a.eml", EML)
    _write(tmp_path / "copy-b.eml", EML)  # byte-identical

    storage = upload.InMemoryStorage()
    report = _import(tmp_path, database, storage)

    assert len(report.imported) == 1
    assert len(report.already_imported) == 1
    assert _count(database, "source_file") == 1
    assert len(storage.objects) == 1
    sha = _sha256(EML)
    assert (BUCKET, upload.storage_key_for(sha)) in storage.objects


def test_resume_continues_a_file_that_failed_its_upload(tmp_path, database):
    _write(tmp_path / "a.eml", EML)
    target_sha = _sha256(EML)
    target_key = upload.storage_key_for(target_sha)

    inner = upload.InMemoryStorage()

    class FlakyStorage:
        def __init__(self, fail_key):
            self.inner = inner
            self.fail_key = fail_key

        def put_object(self, bucket, key, data):
            if key == self.fail_key:
                raise OSError("simulated upload failure")
            return self.inner.put_object(bucket, key, data)

        def object_exists(self, bucket, key):
            return self.inner.object_exists(bucket, key)

    first = _import(tmp_path, database, FlakyStorage(target_key))
    assert len(first.failures) == 1
    assert "upload_object" in first.failures[0].error
    # The fingerprint step still created the source_file row.
    assert _count(database, "source_file") == 1

    second = _import(tmp_path, database, inner)
    assert len(second.imported) == 1
    assert second.imported[0].resumed is True
    assert len(second.failures) == 0
    assert _count(database, "source_file") == 1
    assert _count(database, "page") == 1

    rows = database.query(
        "SELECT step, status FROM pipeline_run ORDER BY id"
    )
    steps = {(r["step"], r["status"]) for r in rows}
    assert ("upload_object", "failed") in steps
    assert ("upload_object", "succeeded") in steps
    assert ("store_text", "succeeded") in steps


class FailingDatabase:
    def __init__(self, inner, matcher):
        self.inner = inner
        self.matcher = matcher
        self.failed = False

    def query(self, sql):
        if not self.failed and self.matcher("query", sql):
            self.failed = True
            raise RuntimeError("simulated database failure")
        return self.inner.query(sql)

    def batch(self, statements):
        if not self.failed and self.matcher("batch", statements):
            self.failed = True
            raise RuntimeError("simulated database failure")
        return self.inner.batch(statements)


@pytest.mark.parametrize(
    "matcher",
    [
        lambda kind, sql: kind == "query" and "INSERT INTO source_file" in sql,
        lambda kind, sql: kind == "batch"
        and any("INSERT INTO pipeline_run" in s and "'pending'" in s for s in sql),
        lambda kind, sql: kind == "query"
        and "INSERT INTO pipeline_run" in sql
        and "'running'" in sql,
    ],
    ids=["create-source-file", "insert-pending", "record-running"],
)
def test_database_failure_setting_up_one_file_does_not_abort_others(
    tmp_path, database, matcher
):
    _write(tmp_path / "a.eml", EML)
    _write(tmp_path / "b.eml", EML.replace(b"Friday", b"Tuesday"))

    storage = upload.InMemoryStorage()
    flaky = FailingDatabase(database, matcher)
    report = _import(tmp_path, flaky, storage)

    assert [result.relative_path for result in report.imported] == ["b.eml"]
    assert len(report.failures) == 1
    assert report.failures[0].relative_path == "a.eml"
    assert "fingerprint" in report.failures[0].error
    assert _count(database, "page") == 1


class MutatingUploadDatabase:
    def __init__(self, inner, path, replacement):
        self.inner = inner
        self.path = path
        self.replacement = replacement
        self.mutated = False

    def query(self, sql):
        rows = self.inner.query(sql)
        if (
            not self.mutated
            and "INSERT INTO pipeline_run" in sql
            and "'upload_object'" in sql
            and "'running'" in sql
        ):
            self.path.write_bytes(self.replacement)
            self.mutated = True
        return rows

    def batch(self, statements):
        return self.inner.batch(statements)


def test_file_changed_after_fingerprint_fails_without_storing_stale_key(
    tmp_path, database
):
    path = tmp_path / "a.eml"
    _write(path, EML)
    storage = upload.InMemoryStorage()
    flaky = MutatingUploadDatabase(
        database, path, EML.replace(b"Friday", b"Tuesday")
    )

    report = _import(tmp_path, flaky, storage)

    assert len(report.imported) == 0
    assert len(report.failures) == 1
    assert report.failures[0].relative_path == "a.eml"
    assert "upload_object" in report.failures[0].error
    assert storage.objects == {}
    assert _count(database, "page") == 0
    statuses = {
        row["status"]
        for row in database.query(
            "SELECT status FROM pipeline_run WHERE step = 'upload_object'"
        )
    }
    assert "failed" in statuses
    assert "succeeded" not in statuses


def test_unsupported_files_are_skipped_and_others_still_import(tmp_path, database):
    _write(tmp_path / "note.txt", b"not an email or pdf")
    _write(tmp_path / "msg.eml", EML)

    storage = upload.InMemoryStorage()
    report = _import(tmp_path, database, storage)

    assert len(report.imported) == 1
    assert len(report.skipped) == 1
    assert report.skipped[0].relative_path == "note.txt"
    assert len(report.failures) == 0


def test_mbox_imports_one_page_per_message(tmp_path, database):
    _write(tmp_path / "thread.mbox", MBOX)

    storage = upload.InMemoryStorage()
    report = _import(tmp_path, database, storage)

    assert len(report.imported) == 1
    assert report.imported[0].page_count == 2
    assert _count(database, "page") == 2
    page_numbers = {
        row["page_number"]
        for row in database.query("SELECT page_number FROM page")
    }
    assert page_numbers == {1, 2}


def test_storage_key_is_content_addressed():
    assert upload.storage_key_for("a" * 64) == f"files/{'a' * 64}"


def test_sql_literal_escapes_embedded_quotes():
    assert upload._sql_literal("O'Reilly") == "'O''Reilly'"


def test_fingerprint_and_extract_failures_are_reported_without_rows(
    tmp_path, database
):
    _write(tmp_path / "broken.pdf", b"%PDF-1.4\nnot a real pdf")
    _write(tmp_path / "ok.eml", EML)

    storage = upload.InMemoryStorage()
    report = _import(tmp_path, database, storage)

    assert len(report.imported) == 1
    assert len(report.failures) == 1
    assert report.failures[0].relative_path == "broken.pdf"
    assert _count(database, "source_file") == 1


# --------------------------------------------------------------------------
# Integration tests (sample corpus through the S3-compatible fake transport)
# --------------------------------------------------------------------------

def test_sample_imports_and_second_run_adds_no_duplicates(database):
    transport = FakeS3Transport()
    storage = make_s3_storage(transport)
    before = _snapshot(SAMPLE)
    engine = RecordingOcrEngine()

    first = _import(SAMPLE, database, storage, engine)
    assert len(first.failures) == 0
    assert _count(database, "source_file") == 17  # 18 files, one genuine duplicate
    assert _count(database, "page") == 20  # 16 single-page + one 4-page thread
    assert len(transport.objects) == 17
    puts_after_first = transport.put_count()

    second = _import(SAMPLE, database, storage)
    assert len(second.imported) == 0
    assert len(second.already_imported) == 18
    assert len(second.failures) == 0
    assert _count(database, "source_file") == 17
    assert _count(database, "page") == 20
    assert len(transport.objects) == 17
    assert transport.put_count() == puts_after_first  # no duplicate R2 objects

    # Every step succeeded for every imported file.
    incomplete = database.query(
        "SELECT COUNT(*) AS n FROM source_file s WHERE NOT EXISTS ("
        "SELECT 1 FROM pipeline_run p WHERE p.source_file_id = s.id "
        "AND p.step = 'store_text' AND p.status = 'succeeded')"
    )
    assert incomplete[0]["n"] == 0

    # RULE-1: the originals are untouched.
    assert _snapshot(SAMPLE) == before


def test_sample_import_resumes_after_an_interrupted_upload(database):
    # Fail the upload of the alphabetically-last file, leaving it incomplete.
    thread_bytes = (SAMPLE / "thread-launch-schedule.pdf").read_bytes()
    fail_key = upload.storage_key_for(_sha256(thread_bytes))
    transport = FlakyS3Transport(fail_key)
    storage = make_s3_storage(transport)

    first = _import(SAMPLE, database, storage, RecordingOcrEngine())
    assert len(first.failures) == 1
    assert "thread-launch-schedule.pdf" in first.failures[0].relative_path
    assert len(first.imported) == 16
    assert _count(database, "source_file") == 17  # fingerprint created the row
    assert _count(database, "page") == 16  # the thread's 4 pages are missing

    # The interrupted step left a failed marker, not a succeeded one.
    failed_rows = database.query(
        "SELECT status FROM pipeline_run WHERE step = 'upload_object' "
        "AND status = 'failed'"
    )
    assert len(failed_rows) == 1

    second = _import(SAMPLE, database, storage)
    assert len(second.failures) == 0
    resumed = [r for r in second.imported if r.resumed]
    assert [r.relative_path for r in resumed] == ["thread-launch-schedule.pdf"]
    assert _count(database, "source_file") == 17
    assert _count(database, "page") == 20
    assert len(transport.objects) == 17

    # The audit trail keeps both the failure and the later success.
    upload_statuses = {
        r["status"]
        for r in database.query(
            "SELECT status FROM pipeline_run WHERE step = 'upload_object'"
        )
    }
    assert "failed" in upload_statuses
    assert "succeeded" in upload_statuses


def test_scanned_page_receives_ocr_text_and_confidence(tmp_path, database):
    scan = SAMPLE / "scan-launch-readiness-note.pdf"
    _write(tmp_path / "scan.pdf", scan.read_bytes())
    engine = RecordingOcrEngine(text="MARIGOLD CONSULTING", confidence=0.88)

    report = _import(tmp_path, database, upload.InMemoryStorage(), engine)

    assert len(report.imported) == 1
    assert len(report.failures) == 0
    rows = database.query("SELECT text, ocr_confidence FROM page")
    assert rows == [{"text": "MARIGOLD CONSULTING", "ocr_confidence": 0.88}]
    assert engine.calls == [[1]]
    steps = {
        row["step"]
        for row in database.query("SELECT DISTINCT step FROM pipeline_run")
    }
    assert "ocr" in steps


def test_digital_pdf_page_keeps_null_confidence(tmp_path, database):
    digital = SAMPLE / "email-01-fieldstone-redlines.pdf"
    _write(tmp_path / "digital.pdf", digital.read_bytes())
    engine = RecordingOcrEngine()

    report = _import(tmp_path, database, upload.InMemoryStorage(), engine)

    assert len(report.imported) == 1
    assert len(report.failures) == 0
    row = database.query("SELECT text, ocr_confidence FROM page")[0]
    assert row["ocr_confidence"] is None
    assert "Fieldstone" in row["text"]
    assert engine.calls == []  # no page needed OCR, so the engine was never asked


def test_scanned_page_without_engine_fails_instead_of_silently_blank(
    tmp_path, database
):
    scan = SAMPLE / "scan-launch-readiness-note.pdf"
    _write(tmp_path / "scan.pdf", scan.read_bytes())

    report = _import(tmp_path, database, upload.InMemoryStorage())  # no engine

    assert len(report.imported) == 0
    assert len(report.failures) == 1
    assert "ocr" in report.failures[0].error
    assert _count(database, "page") == 0
    assert _count(database, "source_file") == 1  # fingerprint created the row


def test_ocr_updates_a_page_stored_before_ocr_existed(tmp_path, database):
    scan = SAMPLE / "scan-launch-readiness-note.pdf"
    _write(tmp_path / "scan.pdf", scan.read_bytes())
    engine = RecordingOcrEngine(text="recovered text", confidence=0.77)

    # Simulate a pre-P4-T1 import that stored the scanned page with empty text,
    # NULL confidence and no "ocr" step in the run log.
    sha = _sha256(scan.read_bytes())
    database.query(
        "INSERT INTO source_file (sha256, filename, mime_type, storage_key,"
        " page_count, imported_at) VALUES "
        f"({upload._sql_literal(sha)}, 'scan.pdf', 'application/pdf', "
        f"'files/{sha}', 1, '2026-12-05T12:00:00Z')"
    )
    source_file_id = database.query(
        "SELECT id FROM source_file WHERE sha256 = " + upload._sql_literal(sha)
    )[0]["id"]
    database.query(
        "INSERT INTO page (source_file_id, page_number, text, ocr_confidence)"
        f" VALUES ({source_file_id}, 1, '', NULL)"
    )
    for step in ("fingerprint", "extract_text", "upload_object", "store_text"):
        database.query(
            "INSERT INTO pipeline_run (source_file_id, step, version, status)"
            f" VALUES ({source_file_id}, {upload._sql_literal(step)}, "
            f"'p3-t3', 'succeeded')"
        )

    report = _import(tmp_path, database, upload.InMemoryStorage(), engine)

    assert len(report.imported) == 1
    assert report.imported[0].resumed is True
    assert len(report.failures) == 0
    rows = database.query("SELECT text, ocr_confidence FROM page")
    assert rows == [{"text": "recovered text", "ocr_confidence": 0.77}]
    statuses = {
        (row["step"], row["status"])
        for row in database.query("SELECT step, status FROM pipeline_run")
    }
    assert ("ocr", "succeeded") in statuses


class PartialOcrEngine:
    """Deterministic engine that omits results for requested pages."""

    def ocr_pages(self, pdf_bytes, page_numbers):
        return ()


def test_partial_ocr_response_fails_and_can_be_retried(tmp_path, database):
    scan = SAMPLE / "scan-launch-readiness-note.pdf"
    _write(tmp_path / "scan.pdf", scan.read_bytes())
    storage = upload.InMemoryStorage()

    first = _import(tmp_path, database, storage, PartialOcrEngine())

    assert len(first.imported) == 0
    assert len(first.failures) == 1
    assert "ocr" in first.failures[0].error
    assert _count(database, "page") == 0
    statuses = {
        (row["step"], row["status"])
        for row in database.query("SELECT step, status FROM pipeline_run")
    }
    assert ("ocr", "failed") in statuses
    assert ("store_text", "succeeded") not in statuses

    engine = RecordingOcrEngine(text="recovered text", confidence=0.77)
    second = _import(tmp_path, database, storage, engine)

    assert len(second.imported) == 1
    assert len(second.failures) == 0
    rows = database.query("SELECT text, ocr_confidence FROM page")
    assert rows == [{"text": "recovered text", "ocr_confidence": 0.77}]


def test_pages_from_extraction_rejects_missing_ocr_result():
    extraction = upload.extract_text.FileExtraction(
        relative_path="scan.pdf",
        format="pdf",
        pages=(
            upload.extract_text.PageText(
                page_number=1, text="", needs_ocr=True
            ),
        ),
    )

    with pytest.raises(RuntimeError):
        upload._pages_from_extraction(extraction, ())


# --------------------------------------------------------------------------
# CLI error handling
# --------------------------------------------------------------------------

def _write_config(directory, **overrides):
    values = {
        "account_id": "0123456789abcdef0123456789abcdef",
        "database_name": "whatwasthatnow-db",
        "r2_bucket_name": BUCKET,
        "migrations_dir": str(REPO_ROOT / "db" / "migrations"),
    }
    values.update(overrides)
    path = Path(directory) / "setup.conf"
    path.write_text(
        "".join(f"{key} = {value}\n" for key, value in values.items()),
        encoding="utf-8",
    )
    return path


def test_main_reports_missing_config_as_clean_error(tmp_path, capsys):
    code = upload.main([
        "--fake-transport",
        "--config", str(tmp_path / "missing.conf"),
    ])
    captured = capsys.readouterr()
    assert code == 1
    assert "configuration error" in captured.err
    assert "Traceback" not in captured.err


def test_main_reports_missing_cleared_folder_as_clean_error(tmp_path, capsys):
    config = _write_config(tmp_path)
    code = upload.main([
        "--fake-transport",
        "--config", str(config),
        "--cleared-folder", str(tmp_path / "missing"),
    ])
    captured = capsys.readouterr()
    assert code == 1
    assert "cleared folder" in captured.err
    assert "Traceback" not in captured.err


def test_main_reports_setup_cloudflare_error_without_traceback(
    tmp_path, capsys, monkeypatch
):
    import setup as setup_module

    config = _write_config(tmp_path)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token-not-a-real-secret")
    monkeypatch.setattr(
        setup_module,
        "build_client",
        lambda config, token: (_ for _ in ()).throw(
            setup_module.cloudflare.CloudflareError("could not reach Cloudflare")
        ),
    )
    code = upload.main([
        "--config", str(config),
        "--cleared-folder", str(tmp_path),
    ])
    captured = capsys.readouterr()
    assert code == 1
    assert "CloudflareError" in captured.err
    assert "Traceback" not in captured.err


def test_main_redacts_secrets_from_unexpected_errors(
    tmp_path, capsys, monkeypatch
):
    import setup as setup_module

    token = "test-token-not-a-real-secret"
    config = _write_config(tmp_path)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", token)
    monkeypatch.setattr(
        setup_module,
        "build_client",
        lambda config, token: (_ for _ in ()).throw(
            RuntimeError(f"unexpected failure with {token}")
        ),
    )
    code = upload.main([
        "--config", str(config),
        "--cleared-folder", str(tmp_path),
    ])
    captured = capsys.readouterr()
    assert code == 1
    assert "RuntimeError" in captured.err
    assert token not in captured.err
    assert "Traceback" not in captured.err
