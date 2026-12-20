"""Tests for P4-T2 detail extraction (dates, sender, recipients, Bates).

The parser in ``ingest/extract_details.py`` is pure, so its unit tests drive it
with invented text fixtures and never touch a file, the clock or the network.
The integration tests import the committed invented corpus under
``data/sample/`` through ``ingest/upload.py``'s in-memory seams and check the
phase's "Done when" gates: sent dates match the answer key, the sender and
recipients land in ``identifier`` and ``participant`` as canonical deduplicated
values, missing values are stored as unknown (``NULL``, never a placeholder),
and a second run adds no duplicate rows. Every test builds its own throwaway
database, so tests are independent, order-free and share no mutable state.
"""

import datetime
import hashlib
import importlib.util
import json
import sys
from email.utils import parsedate_to_datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE = REPO_ROOT / "data" / "sample"
BUCKET = "whatwasthatnow-files"
FIXED_NOW = datetime.datetime(2026, 12, 5, 12, 0, 0, tzinfo=datetime.timezone.utc)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


extract_details = _load("extract_details", REPO_ROOT / "ingest" / "extract_details.py")
upload = _load("upload", REPO_ROOT / "ingest" / "upload.py")

sys.path.insert(0, str(REPO_ROOT / "tests"))
from schema_support import FixtureDatabase  # noqa: E402


# --------------------------------------------------------------------------
# Unit-test fixtures (invented text, no files)
# --------------------------------------------------------------------------

EML_TEXT = (
    "From: Priya Nandakumar <priya.nandakumar@example.com>\n"
    "To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
    "Cc: Tomas Okonkwo <tomas.okonkwo@example.com>\n"
    "Subject: Launch note\n"
    "Date: Mon, 14 Dec 2026 09:30:00 -0500\n"
    "\n"
    "The launch review is Friday.\n"
)

PDF_PAGE_TEXT = (
    "From: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
    "To: Tomas Okonkwo <tomas.okonkwo@example.com>, Priya Nandakumar\n"
    "<priya.nandakumar@example.com>\n"
    "Subject: Battery pack inspection - Monday\n"
    "Date: Mon, 16 Nov 2026 12:30:00 -0500\n"
    "Once the truck is unloaded I will inspect all forty packs.\n"
)


# --------------------------------------------------------------------------
# Parsing unit tests
# --------------------------------------------------------------------------

def test_email_from_pdf_page_with_wrapped_to_parses_all_fields():
    details = extract_details.parse_details(PDF_PAGE_TEXT)

    assert details.kind == "email"
    assert details.subject == "Battery pack inspection - Monday"
    assert details.sent_at == "2026-11-16T12:30:00-05:00"
    assert details.sent_at_precision == "second"
    assert details.time_zone == "-0500"
    assert details.sender == "mara.chen-fernandez@example.com"
    assert details.to == (
        "tomas.okonkwo@example.com",
        "priya.nandakumar@example.com",
    )
    assert details.cc == ()
    assert details.bcc == ()


def test_email_from_eml_text_with_blank_line_parses_cc():
    details = extract_details.parse_details(EML_TEXT)

    assert details.kind == "email"
    assert details.subject == "Launch note"
    assert details.sent_at == "2026-12-14T09:30:00-05:00"
    assert details.sender == "priya.nandakumar@example.com"
    assert details.to == ("mara.chen-fernandez@example.com",)
    assert details.cc == ("tomas.okonkwo@example.com",)


def test_email_with_multiple_to_and_a_bcc_parses_each_recipient():
    text = (
        "From: Priya Nandakumar <priya.nandakumar@example.com>\n"
        "To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
        "To: Tomas Okonkwo <tomas.okonkwo@example.com>\n"
        "Bcc: Amara Diallo <amara.diallo@example.com>\n"
        "Subject: Launch note\n"
        "Date: Mon, 14 Dec 2026 09:30:00 -0500\n"
        "\n"
        "The launch review is Friday.\n"
    )
    details = extract_details.parse_details(text)

    assert details.to == (
        "mara.chen-fernandez@example.com",
        "tomas.okonkwo@example.com",
    )
    assert details.bcc == ("amara.diallo@example.com",)


def test_from_display_name_without_address_keeps_sender_unknown():
    # P3-T2 already decoded the header, so the parser sees the display name
    # with no email address; the sender must stay unknown, never guessed.
    text = (
        "From: Jos\u00e9 Ruiz\n"
        "To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
        "Subject: Launch note\n"
        "Date: Mon, 14 Dec 2026 09:30:00 -0500\n"
        "\n"
        "Body.\n"
    )
    details = extract_details.parse_details(text)

    assert details.sender is None
    assert details.to == ("mara.chen-fernandez@example.com",)


def test_email_keeps_no_document_date_separate_from_sent_date():
    details = extract_details.parse_details(EML_TEXT)

    assert details.document_date is None
    assert details.sent_at is not None


def test_canonical_email_addresses_lowercases_and_deduplicates():
    addresses = extract_details.canonical_email_addresses(
        "Mara Chen-Fernandez <MARA@Example.com>, mara@example.com"
    )
    assert addresses == ("mara@example.com",)


def test_canonical_email_addresses_drop_entries_without_an_address():
    assert extract_details.canonical_email_addresses("") == ()
    assert extract_details.canonical_email_addresses("   ") == ()
    assert extract_details.canonical_email_addresses("no address here") == ()


def test_parse_sent_date_returns_iso_precision_and_offset():
    assert extract_details.parse_sent_date(
        "Thu, 12 Nov 2026 09:14:00 -0500"
    ) == ("2026-11-12T09:14:00-05:00", "second", "-0500")


def test_parse_sent_date_missing_or_unparseable_is_unknown():
    assert extract_details.parse_sent_date(None) == (None, "unknown", None)
    assert extract_details.parse_sent_date("") == (None, "unknown", None)
    assert extract_details.parse_sent_date("   ") == (None, "unknown", None)
    assert extract_details.parse_sent_date("not a date") == (None, "unknown", None)


def test_extract_document_date_returns_iso_day():
    assert extract_details.extract_document_date(
        "LAUNCH READINESS NOTE\n20 NOVEMBER 2026\n"
    ) == "2026-11-20"


def test_extract_document_date_requires_a_full_date():
    # A day+month with no year is not a document date, and an unknown month is
    # never guessed into a value.
    assert extract_details.extract_document_date("on 23 November") is None
    assert extract_details.extract_document_date("20 FEBRUTIARY 2026") is None
    assert extract_details.extract_document_date("") is None


def test_extract_bates_number_recognizes_label_and_prefix_forms():
    assert extract_details.extract_bates_number("BATES 000123") == "000123"
    assert (
        extract_details.extract_bates_number("MARIGOLD-000456")
        == "MARIGOLD-000456"
    )
    assert extract_details.extract_bates_number("no stamp here") is None
    assert extract_details.extract_bates_number("") is None


def test_document_without_headers_becomes_letter_with_unknown_sent_date():
    text = (
        "MARIGOLD CONSULTING\n\nLAUNCH READINESS NOTE\n20 NOVEMBER 2026\n\n"
        "SAM WHITFIELD\n"
    )
    details = extract_details.parse_details(text)

    assert details.kind == "letter"
    assert details.document_date == "2026-11-20"
    assert details.sent_at is None
    assert details.sent_at_precision == "unknown"
    assert details.time_zone is None
    assert details.sender is None
    assert details.to == ()
    assert details.cc == ()
    assert details.bcc == ()


def test_blank_text_returns_no_details():
    assert extract_details.parse_details("") is None
    assert extract_details.parse_details("   \n  ") is None


def _write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


# --------------------------------------------------------------------------
# Integration tests (sample corpus through the in-memory seams)
# --------------------------------------------------------------------------

SCAN_OCR_TEXT = (
    "MARIGOLD CONSULTING\n\nLAUNCH READINESS NOTE\n20 NOVEMBER 2026\n\n"
    "THE PORTER PILOT CAN START ON 23 NOVEMBER ONCE THE\n"
    "BATTERY INSPECTION IS SIGNED OFF. PACK 27 STAYS QUARANTINED.\n\n"
    "SAM WHITFIELD\n"
)


class ScanOcrEngine:
    """Deterministic OCR engine returning the scanned note's invented text."""

    def ocr_pages(self, pdf_bytes, page_numbers):
        return tuple(
            upload.ocr.OcrResult(number, SCAN_OCR_TEXT, 0.9)
            for number in page_numbers
        )


@pytest.fixture
def database():
    with FixtureDatabase() as db:
        yield db


def _import_sample(database):
    return upload.import_cleared_folder(
        SAMPLE,
        upload.InMemoryDatabase(database.connection),
        upload.InMemoryStorage(),
        BUCKET,
        clock=lambda: FIXED_NOW,
        ocr_engine=ScanOcrEngine(),
    )


def _answer_key_emails():
    return json.loads(
        (SAMPLE / "answer-key.json").read_text(encoding="utf-8")
    )["emails"]


def _db_email_identities(database):
    """Return ``{(sent instant, sender address, subject)}`` for stored emails."""
    rows = database.connection.execute(
        "SELECT c.subject, c.sent_at, i.value AS sender "
        "FROM communication c "
        "JOIN participant p ON p.communication_id = c.id AND p.role = 'sender' "
        "JOIN identifier i ON i.id = p.identifier_id "
        "WHERE c.kind = 'email'"
    ).fetchall()
    return {
        (datetime.datetime.fromisoformat(sent_at), sender, subject)
        for subject, sent_at, sender in rows
    }


def test_sample_sent_dates_match_answer_key(database):
    _import_sample(database)

    expected = {
        (
            parsedate_to_datetime(email["sent_date"]),
            email["author"]["address"],
            email["subject"],
        )
        for email in _answer_key_emails()
    }
    assert _db_email_identities(database) == expected


def test_sample_identifiers_are_deduplicated_and_roles_are_correct(database):
    _import_sample(database)

    # Eight distinct addresses in the corpus; Priya's two addresses stay two
    # identifier rows, and no address appears twice.
    identifiers = database.connection.execute(
        "SELECT type, value FROM identifier ORDER BY value"
    ).fetchall()
    assert [row[0] for row in identifiers] == ["email"] * len(identifiers)
    assert {row[1] for row in identifiers} == {
        "priya.nandakumar@example.com",
        "priya.nandakumar@example.net",
        "mara.chen-fernandez@example.com",
        "tomas.okonkwo@example.com",
        "amara.diallo@example.com",
        "lena.ruiz@example.com",
        "diego.santos@example.org",
        "sam.whitfield@example.net",
    }

    # The fourth thread message: Priya wrote it (author + sender) to Mara and
    # Tomas, and Cc'd Amara, who is not a recipient of the first message.
    roles = database.connection.execute(
        "SELECT i.value, p.role FROM participant p "
        "JOIN identifier i ON i.id = p.identifier_id "
        "JOIN communication c ON c.id = p.communication_id "
        "WHERE c.kind = 'email' AND c.sent_at = '2026-11-12T13:20:00-05:00' "
        "ORDER BY i.value, p.role"
    ).fetchall()
    assert roles == [
        ("amara.diallo@example.com", "cc"),
        ("mara.chen-fernandez@example.com", "to"),
        ("priya.nandakumar@example.com", "author"),
        ("priya.nandakumar@example.com", "sender"),
        ("tomas.okonkwo@example.com", "to"),
    ]


def test_scanned_note_becomes_a_letter_with_unknown_sent_date(database):
    _import_sample(database)

    rows = database.connection.execute(
        "SELECT kind, subject, sent_at, sent_at_precision, time_zone, "
        "document_date, bates_number FROM communication WHERE kind = 'letter'"
    ).fetchall()
    assert rows == [("letter", None, None, "unknown", None, "2026-11-20", None)]

    # The letter has no sender or recipients: no identifier or participant
    # rows link to it.
    count = database.connection.execute(
        "SELECT COUNT(*) FROM participant p "
        "JOIN communication c ON c.id = p.communication_id "
        "WHERE c.kind = 'letter'"
    ).fetchone()[0]
    assert count == 0


def test_second_run_adds_no_duplicate_details(database):
    first = _import_sample(database)
    assert len(first.failures) == 0
    assert database.connection.execute(
        "SELECT COUNT(*) FROM communication"
    ).fetchone()[0] == 20

    second = _import_sample(database)
    assert len(second.imported) == 0
    assert len(second.already_imported) == 18
    assert database.connection.execute(
        "SELECT COUNT(*) FROM communication"
    ).fetchone()[0] == 20
    assert database.connection.execute(
        "SELECT COUNT(*) FROM identifier"
    ).fetchone()[0] == 8


def test_file_imported_before_details_gains_details_on_rerun(tmp_path, database):
    eml_bytes = EML_TEXT.encode("utf-8")
    _write(tmp_path / "note.eml", eml_bytes)
    sha = hashlib.sha256(eml_bytes).hexdigest()
    upload_db = upload.InMemoryDatabase(database.connection)

    # Simulate a P4-T1 import: the source_file and page rows exist and every
    # step up to store_text succeeded, but store_details never ran.
    upload_db.query(
        "INSERT INTO source_file (sha256, filename, mime_type, storage_key,"
        " page_count, imported_at) VALUES "
        f"({upload._sql_literal(sha)}, 'note.eml', 'message/rfc822', "
        f"'files/{sha}', 1, '2026-12-05T12:00:00Z')"
    )
    source_file_id = upload_db.query(
        "SELECT id FROM source_file WHERE sha256 = " + upload._sql_literal(sha)
    )[0]["id"]
    upload_db.query(
        "INSERT INTO page (source_file_id, page_number, text, ocr_confidence)"
        f" VALUES ({source_file_id}, 1, {upload._sql_literal(EML_TEXT)}, NULL)"
    )
    for step in ("fingerprint", "extract_text", "upload_object", "store_text"):
        upload_db.query(
            "INSERT INTO pipeline_run (source_file_id, step, version, status)"
            f" VALUES ({source_file_id}, {upload._sql_literal(step)}, "
            f"'p4-t1', 'succeeded')"
        )

    report = upload.import_cleared_folder(
        tmp_path, upload_db, upload.InMemoryStorage(), BUCKET,
        clock=lambda: FIXED_NOW,
    )

    assert len(report.imported) == 1
    assert report.imported[0].resumed is True
    assert len(report.failures) == 0
    assert database.connection.execute(
        "SELECT COUNT(*) FROM communication WHERE kind = 'email'"
    ).fetchone()[0] == 1
    assert database.connection.execute(
        "SELECT COUNT(*) FROM participant"
    ).fetchone()[0] == 4  # author, sender, one To and one Cc recipient
    steps = {
        row["step"]
        for row in upload_db.query(
            "SELECT step FROM pipeline_run WHERE source_file_id = "
            + str(source_file_id)
        )
    }
    assert "store_details" in steps


def test_parse_sent_date_derives_time_zone_from_named_or_commented_offset():
    assert extract_details.parse_sent_date(
        "Thu, 12 Nov 2026 09:14:00 -0500 (EST)"
    ) == ("2026-11-12T09:14:00-05:00", "second", "-0500")
    assert extract_details.parse_sent_date(
        "Thu, 12 Nov 2026 09:14:00 EST"
    ) == ("2026-11-12T09:14:00-05:00", "second", "-0500")
    assert extract_details.parse_sent_date(
        "Thu, 12 Nov 2026 09:14:00"
    ) == ("2026-11-12T09:14:00", "second", None)


def test_extract_document_date_rejects_invalid_days_and_inline_or_ambiguous_dates():
    assert extract_details.extract_document_date("32 NOVEMBER 2026") is None
    assert extract_details.extract_document_date("00 NOVEMBER 2026") is None
    assert extract_details.extract_document_date(
        "Our call on 15 October 2026 is still on."
    ) is None
    assert extract_details.extract_document_date(
        "NOTE\n20 NOVEMBER 2026\n23 NOVEMBER 2026\n"
    ) is None
    assert extract_details.extract_document_date(
        "\n" * 10 + "20 NOVEMBER 2026\n"
    ) is None


def test_email_without_from_and_after_leading_stamp_is_parsed_as_email():
    text = (
        "BATES 000123\n"
        "To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
        "Subject: Without From\n"
        "Date: Thu, 12 Nov 2026 09:14:00 -0500 (EST)\n"
        "\n"
        "Body.\n"
    )
    details = extract_details.parse_details(text)

    assert details.kind == "email"
    assert details.subject == "Without From"
    assert details.sent_at == "2026-11-12T09:14:00-05:00"
    assert details.time_zone == "-0500"
    assert details.sender is None
    assert details.to == ("mara.chen-fernandez@example.com",)
    assert details.bates_number == "000123"


def test_failed_detail_batch_rolls_back_and_resumes_without_duplicates(
    tmp_path, database
):
    eml_bytes = EML_TEXT.encode("utf-8")
    _write(tmp_path / "note.eml", eml_bytes)
    upload_db = upload.InMemoryDatabase(database.connection)
    database.connection.execute(
        "CREATE TRIGGER fail_participant BEFORE INSERT ON participant "
        "WHEN NEW.role = 'to' BEGIN SELECT RAISE(ABORT, 'simulated'); END"
    )
    database.connection.commit()

    failed = upload.import_cleared_folder(
        tmp_path, upload_db, upload.InMemoryStorage(), BUCKET,
        clock=lambda: FIXED_NOW,
    )
    assert len(failed.failures) == 1
    assert "store_details" in failed.failures[0].error
    assert database.connection.execute(
        "SELECT COUNT(*) FROM communication"
    ).fetchone()[0] == 0
    assert database.connection.execute(
        "SELECT COUNT(*) FROM appearance"
    ).fetchone()[0] == 0
    assert database.connection.execute(
        "SELECT COUNT(*) FROM identifier"
    ).fetchone()[0] == 0

    database.connection.execute("DROP TRIGGER fail_participant")
    database.connection.commit()
    resumed = upload.import_cleared_folder(
        tmp_path, upload_db, upload.InMemoryStorage(), BUCKET,
        clock=lambda: FIXED_NOW,
    )
    assert len(resumed.failures) == 0
    assert len(resumed.imported) == 1
    assert database.connection.execute(
        "SELECT COUNT(*) FROM communication"
    ).fetchone()[0] == 1
    assert database.connection.execute(
        "SELECT COUNT(*) FROM participant"
    ).fetchone()[0] == 4


def test_existing_identifier_with_different_case_and_padding_is_reused(
    tmp_path, database
):
    eml_bytes = EML_TEXT.encode("utf-8")
    _write(tmp_path / "note.eml", eml_bytes)
    database.connection.execute(
        "INSERT INTO identifier (type, value) VALUES "
        "('email', '  PRIYA.NANDAKUMAR@Example.com  ')"
    )
    database.connection.commit()
    existing_id = database.connection.execute(
        "SELECT id FROM identifier"
    ).fetchone()[0]

    report = upload.import_cleared_folder(
        tmp_path,
        upload.InMemoryDatabase(database.connection),
        upload.InMemoryStorage(),
        BUCKET,
        clock=lambda: FIXED_NOW,
    )

    assert len(report.failures) == 0
    assert len(report.imported) == 1
    rows = database.connection.execute(
        "SELECT DISTINCT i.id FROM participant p "
        "JOIN identifier i ON i.id = p.identifier_id "
        "WHERE p.role IN ('author', 'sender')"
    ).fetchall()
    assert rows == [(existing_id,)]
    count = database.connection.execute(
        "SELECT COUNT(*) FROM identifier WHERE lower(trim(value)) = "
        "'priya.nandakumar@example.com'"
    ).fetchone()[0]
    assert count == 1


def test_existing_appearance_reconciles_missing_participants(database):
    _import_sample(database)
    upload_db = upload.InMemoryDatabase(database.connection)
    communication_id = database.connection.execute(
        "SELECT communication_id FROM appearance ORDER BY id LIMIT 1"
    ).fetchone()[0]
    database.connection.execute(
        "DELETE FROM participant WHERE communication_id = ?", (communication_id,)
    )
    database.connection.commit()
    source_file_id = database.connection.execute(
        "SELECT source_file_id FROM appearance WHERE communication_id = ?",
        (communication_id,),
    ).fetchone()[0]

    upload._store_details(upload_db, source_file_id)

    count = database.connection.execute(
        "SELECT COUNT(*) FROM participant WHERE communication_id = ?",
        (communication_id,),
    ).fetchone()[0]
    assert count > 0
    assert database.connection.execute(
        "SELECT COUNT(*) FROM communication"
    ).fetchone()[0] == 20


def test_bates_number_is_persisted_on_the_communication(tmp_path, database):
    text = EML_TEXT + "BATES 000123\n"
    eml_bytes = text.encode("utf-8")
    _write(tmp_path / "stamped.eml", eml_bytes)

    report = upload.import_cleared_folder(
        tmp_path,
        upload.InMemoryDatabase(database.connection),
        upload.InMemoryStorage(),
        BUCKET,
        clock=lambda: FIXED_NOW,
    )

    assert len(report.failures) == 0
    assert len(report.imported) == 1
    rows = database.connection.execute(
        "SELECT subject, bates_number FROM communication WHERE kind = 'email'"
    ).fetchall()
    assert rows == [("Launch note", "000123")]
