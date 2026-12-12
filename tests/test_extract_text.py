"""Tests for P3-T2 text extraction from digital PDFs and email files.

The ingest module extracts text page by page from digital PDFs and from
``.eml``/``.mbox`` email files without modifying the originals. PDF tests read
only the invented committed corpus under ``data/sample/``; email tests build
invented fixtures inside a temporary directory, so no test ever touches a real
document or a real email account.

The module is loaded by file location, like the fingerprint tests, so the tests
do not depend on the working directory or on how the repository is imported.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE = REPO_ROOT / "data" / "sample"

_SPEC = importlib.util.spec_from_file_location(
    "extract_text", REPO_ROOT / "ingest" / "extract_text.py"
)
extract_text = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = extract_text
_SPEC.loader.exec_module(extract_text)


def _write(path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _snapshot(path: Path) -> bytes:
    return path.read_bytes()


EML_BYTES = (
    b"From: Priya Nandakumar <priya.nandakumar@example.com>\n"
    b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
    b"Cc: Tomas Okonkwo <tomas.okonkwo@example.com>\n"
    b"Subject: Launch readiness note\n"
    b"Date: Mon, 14 Dec 2026 09:30:00 -0500\n"
    b"\n"
    b"The launch readiness review is scheduled for Friday.\n"
    b"Please bring the battery test results.\n"
)

MBOX_BYTES = (
    b"From priya.nandakumar@example.com Mon Dec 14 09:30:00 2026\n"
    b"From: Priya Nandakumar <priya.nandakumar@example.com>\n"
    b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
    b"Subject: Launch readiness note\n"
    b"Date: Mon, 14 Dec 2026 09:30:00 -0500\n"
    b"\n"
    b"The launch readiness review is scheduled for Friday.\n"
    b"\n"
    b"From mara.chen-fernandez@example.com Mon Dec 14 10:15:00 2026\n"
    b"From: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
    b"To: Priya Nandakumar <priya.nandakumar@example.com>\n"
    b"Subject: Re: Launch readiness note\n"
    b"Date: Mon, 14 Dec 2026 10:15:00 -0500\n"
    b"\n"
    b"Confirmed.\n"
)


def test_single_email_pdf_extracts_one_page():
    result = extract_text.extract_file(
        SAMPLE / "email-01-fieldstone-redlines.pdf"
    )

    assert result.format == "pdf"
    assert len(result.pages) == 1
    page = result.pages[0]
    assert page.page_number == 1
    assert page.needs_ocr is False
    assert "From: Lena Ruiz <lena.ruiz@example.com>" in page.text
    assert "Subject: Fieldstone supply agreement - redlines" in page.text
    assert "late-delivery remedy in clause 7" in page.text


def test_thread_pdf_extracts_each_page():
    result = extract_text.extract_file(SAMPLE / "thread-launch-schedule.pdf")

    assert result.format == "pdf"
    assert [page.page_number for page in result.pages] == [1, 2, 3, 4]
    assert all(page.needs_ocr is False for page in result.pages)

    first_lines = [page.text.splitlines()[0] for page in result.pages]
    assert first_lines == [
        "From: Priya Nandakumar <priya.nandakumar@example.com>",
        "From: Mara Chen-Fernandez <mara.chen-fernandez@example.com>",
        "From: Tomas Okonkwo <tomas.okonkwo@example.com>",
        "From: Priya Nandakumar <priya.nandakumar@example.com>",
    ]
    assert "Cc: Amara Diallo <amara.diallo@example.com>" in result.pages[3].text
    for page in result.pages:
        assert "From:" in page.text
        assert "Subject:" in page.text


def test_scan_pdf_reports_needs_ocr_not_guessed():
    result = extract_text.extract_file(SAMPLE / "scan-launch-readiness-note.pdf")

    assert result.format == "pdf"
    assert len(result.pages) == 1
    page = result.pages[0]
    assert page.needs_ocr is True
    assert page.text.strip() == ""


def test_eml_extracts_headers_and_body(tmp_path):
    path = tmp_path / "message.eml"
    _write(path, EML_BYTES)

    result = extract_text.extract_file(path)

    assert result.format == "eml"
    assert len(result.messages) == 1
    message = result.messages[0]
    assert message.message_index == 1
    assert "From: Priya Nandakumar <priya.nandakumar@example.com>" in message.text
    assert "To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>" in message.text
    assert "Cc: Tomas Okonkwo <tomas.okonkwo@example.com>" in message.text
    assert "Subject: Launch readiness note" in message.text
    assert "Date: Mon, 14 Dec 2026 09:30:00 -0500" in message.text
    assert "The launch readiness review is scheduled for Friday." in message.text


def test_eml_module_parses_in_memory_bytes():
    messages = extract_text.extract_eml(EML_BYTES)

    assert len(messages) == 1
    assert "Subject: Launch readiness note" in messages[0].text


def test_mbox_extracts_each_message(tmp_path):
    path = tmp_path / "thread.mbox"
    _write(path, MBOX_BYTES)

    result = extract_text.extract_file(path)

    assert result.format == "mbox"
    assert [message.message_index for message in result.messages] == [1, 2]
    assert "Subject: Launch readiness note" in result.messages[0].text
    assert "scheduled for Friday." in result.messages[0].text
    assert "Subject: Re: Launch readiness note" in result.messages[1].text
    assert "Confirmed." in result.messages[1].text


def test_extraction_never_modifies_originals(tmp_path):
    pdf_path = SAMPLE / "email-01-fieldstone-redlines.pdf"
    eml_path = tmp_path / "message.eml"
    mbox_path = tmp_path / "thread.mbox"
    _write(eml_path, EML_BYTES)
    _write(mbox_path, MBOX_BYTES)

    before = {
        "pdf": _snapshot(pdf_path),
        "eml": _snapshot(eml_path),
        "mbox": _snapshot(mbox_path),
    }
    extract_text.extract_file(pdf_path)
    extract_text.extract_file(eml_path)
    extract_text.extract_file(mbox_path)
    after = {
        "pdf": _snapshot(pdf_path),
        "eml": _snapshot(eml_path),
        "mbox": _snapshot(mbox_path),
    }

    assert before == after


def test_unsupported_file_type_is_rejected(tmp_path):
    path = tmp_path / "notes.txt"
    _write(path, b"plain text")

    with pytest.raises(ValueError, match="unsupported file type"):
        extract_text.extract_file(path)


def test_folder_extracts_supported_and_reports_unsupported(tmp_path):
    cleared = tmp_path / "cleared"
    _write(cleared / "message.eml", EML_BYTES)
    _write(cleared / "sub" / "thread.mbox", MBOX_BYTES)
    _write(cleared / "notes.txt", b"plain text")

    results, failures = extract_text.extract_folder_with_errors(cleared)

    assert [result.relative_path for result in results] == [
        "message.eml",
        "sub/thread.mbox",
    ]
    assert results[0].format == "eml"
    assert results[1].format == "mbox"
    assert [failure.relative_path for failure in failures] == ["notes.txt"]
    assert "unsupported file type" in failures[0].error


def test_folder_missing_raises(tmp_path):
    missing = tmp_path / "typo"

    with pytest.raises(NotADirectoryError):
        extract_text.extract_folder(missing)


def test_folder_is_read_only(tmp_path):
    cleared = tmp_path / "cleared"
    _write(cleared / "message.eml", EML_BYTES)

    before = {p.relative_to(cleared).as_posix(): p.read_bytes()
              for p in cleared.rglob("*") if p.is_file()}
    extract_text.extract_folder(cleared)
    after = {p.relative_to(cleared).as_posix(): p.read_bytes()
             for p in cleared.rglob("*") if p.is_file()}

    assert before == after


def test_main_prints_json_and_returns_zero(tmp_path, capsys):
    cleared = tmp_path / "cleared"
    _write(cleared / "message.eml", EML_BYTES)

    assert extract_text.main(["--cleared-folder", str(cleared)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert '"format": "eml"' in captured.out
    assert "Launch readiness note" in captured.out
