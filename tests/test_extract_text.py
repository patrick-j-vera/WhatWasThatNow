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


def _single_page_text_pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET\n".encode("ascii")
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [5 0 R] /Count 1 >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        4: (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"endstream"
        ),
        5: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents 4 0 R >>"
        ),
    }
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode("ascii")
        out += objects[number]
        out += b"\nendobj\n"
    xref_position = len(out)
    out += f"xref\n0 {max(objects) + 1}\n".encode("ascii")
    out += b"0000000000 65535 f \n"
    for number in range(1, max(objects) + 1):
        out += f"{offsets[number]:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {max(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_position}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)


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

ENCODED_EML_BYTES = (
    b"From: =?utf-8?q?Jos=C3=A9_Ruiz?=\n"
    b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
    b"To: Tomas Okonkwo <tomas.okonkwo@example.com>\n"
    b"Bcc: Amara Diallo <amara.diallo@example.com>\n"
    b"Reply-To: Priya Nandakumar <priya.nandakumar@example.com>\n"
    b"Subject: =?utf-8?q?R=C3=A9sum=C3=A9_of_launch_notes?=\n"
    b"Date: Mon, 14 Dec 2026 09:30:00 -0500\n"
    b"Message-ID: <launch-notes-1@example.com>\n"
    b"\n"
    b"The launch notes are attached.\n"
)

HTML_EML_BYTES = (
    b"From: Priya Nandakumar <priya.nandakumar@example.com>\n"
    b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
    b"Subject: HTML launch note\n"
    b"MIME-Version: 1.0\n"
    b"Content-Type: text/html; charset=utf-8\n"
    b"\n"
    b"<html><body><p>Hello <b>Mara</b>,</p>"
    b"<p>The launch review is Friday &amp; the battery tests are done.</p>"
    b"<script>alert('not evidence')</script></body></html>\n"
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


def test_stamp_only_pdf_page_is_flagged_for_ocr(tmp_path):
    path = tmp_path / "stamped.pdf"
    _write(path, _single_page_text_pdf("CONF-000123"))

    result = extract_text.extract_file(path)

    page = result.pages[0]
    assert page.text.strip() == "CONF-000123"
    assert page.needs_ocr is True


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
    assert message.is_empty is False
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


def test_eml_preserves_all_recipients_and_decodes_headers(tmp_path):
    path = tmp_path / "encoded.eml"
    _write(path, ENCODED_EML_BYTES)

    message = extract_text.extract_file(path).messages[0]

    assert "Jos\u00e9 Ruiz" in message.text
    assert "From:" in message.text
    assert "To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>" in message.text
    assert "To: Tomas Okonkwo <tomas.okonkwo@example.com>" in message.text
    assert "Bcc: Amara Diallo <amara.diallo@example.com>" in message.text
    assert "Reply-To: Priya Nandakumar <priya.nandakumar@example.com>" in message.text
    assert "Subject: R\u00e9sum\u00e9 of launch notes" in message.text
    assert "Message-ID: <launch-notes-1@example.com>" in message.text
    assert "=?utf-8?q?" not in message.text


def test_html_only_eml_is_stored_as_plain_text(tmp_path):
    path = tmp_path / "message.eml"
    _write(path, HTML_EML_BYTES)

    message = extract_text.extract_file(path).messages[0]

    assert message.is_empty is False
    assert "Hello Mara," in message.text
    assert "The launch review is Friday & the battery tests are done." in message.text
    assert "<p>" not in message.text
    assert "<b>" not in message.text
    assert "not evidence" not in message.text


def test_empty_plain_alternative_falls_back_to_html(tmp_path):
    path = tmp_path / "alternative.eml"
    _write(
        path,
        b"From: Priya Nandakumar <priya.nandakumar@example.com>\n"
        b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
        b"Subject: Empty plain alternative\n"
        b"MIME-Version: 1.0\n"
        b"Content-Type: multipart/alternative; boundary=alt\n"
        b"\n"
        b"--alt\n"
        b"Content-Type: text/plain; charset=utf-8\n"
        b"\n"
        b"   \n"
        b"--alt\n"
        b"Content-Type: text/html; charset=utf-8\n"
        b"\n"
        b"<p>Real body here.</p>\n"
        b"--alt--\n",
    )

    message = extract_text.extract_file(path).messages[0]

    assert message.is_empty is False
    assert "Real body here." in message.text
    assert "<p>" not in message.text


def test_empty_eml_is_marked_empty():
    messages = extract_text.extract_eml(b"")

    assert len(messages) == 1
    assert messages[0].text == ""
    assert messages[0].is_empty is True


def test_header_only_eml_is_marked_empty(tmp_path):
    path = tmp_path / "header-only.eml"
    _write(path, b"From: a@example.com\nSubject: gone\n\n")

    message = extract_text.extract_file(path).messages[0]

    assert message.is_empty is True
    assert "Subject: gone" in message.text


def test_non_email_bytes_fail_extraction(tmp_path):
    path = tmp_path / "corrupt.eml"
    _write(path, b"\x00\x01 not an email at all\nrandom bytes\n")

    with pytest.raises(ValueError, match="no recognized headers"):
        extract_text.extract_file(path)


def test_plain_text_attachment_is_not_the_body(tmp_path):
    path = tmp_path / "mixed.eml"
    _write(
        path,
        b"From: Priya Nandakumar <priya.nandakumar@example.com>\n"
        b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
        b"Subject: Mixed body and attachment\n"
        b"MIME-Version: 1.0\n"
        b"Content-Type: multipart/mixed; boundary=mix\n"
        b"\n"
        b"--mix\n"
        b"Content-Type: text/html; charset=utf-8\n"
        b"\n"
        b"<p>REAL BODY</p>\n"
        b"--mix\n"
        b"Content-Type: text/plain; charset=utf-8\n"
        b"Content-Disposition: attachment; filename=notes.txt\n"
        b"\n"
        b"ATTACHMENT CONTENT\n"
        b"--mix--\n",
    )

    message = extract_text.extract_file(path).messages[0]

    assert "REAL BODY" in message.text
    assert "ATTACHMENT CONTENT" not in message.text
    assert message.is_empty is False


def test_blank_body_with_attachment_is_marked_empty(tmp_path):
    path = tmp_path / "attachment-only.eml"
    _write(
        path,
        b"From: Priya Nandakumar <priya.nandakumar@example.com>\n"
        b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
        b"Subject: Attachment only\n"
        b"MIME-Version: 1.0\n"
        b"Content-Type: multipart/mixed; boundary=mix\n"
        b"\n"
        b"--mix\n"
        b"Content-Type: text/html; charset=utf-8\n"
        b"\n"
        b"   \n"
        b"--mix\n"
        b"Content-Type: text/plain; charset=utf-8\n"
        b"Content-Disposition: attachment; filename=notes.txt\n"
        b"\n"
        b"ATTACHMENT CONTENT\n"
        b"--mix--\n",
    )

    message = extract_text.extract_file(path).messages[0]

    assert "ATTACHMENT CONTENT" not in message.text
    assert message.is_empty is True


def test_forwarded_message_attachment_is_not_the_body(tmp_path):
    path = tmp_path / "forwarded.eml"
    _write(
        path,
        b"From: Priya Nandakumar <priya.nandakumar@example.com>\n"
        b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
        b"Subject: Forwarded only\n"
        b"MIME-Version: 1.0\n"
        b"Content-Type: multipart/mixed; boundary=mix\n"
        b"\n"
        b"--mix\n"
        b"Content-Type: text/plain; charset=utf-8\n"
        b"\n"
        b"   \n"
        b"--mix\n"
        b"Content-Type: message/rfc822\n"
        b"Content-Disposition: attachment; filename=earlier.eml\n"
        b"\n"
        b"From: a@example.com\n"
        b"To: b@example.com\n"
        b"Subject: forwarded only\n"
        b"\n"
        b"FORWARDED INNER BODY SECRET\n"
        b"--mix--\n",
    )

    message = extract_text.extract_file(path).messages[0]

    assert "FORWARDED INNER BODY SECRET" not in message.text
    assert message.is_empty is True


def test_unknown_charset_still_yields_the_body(tmp_path):
    path = tmp_path / "unknown-charset.eml"
    _write(
        path,
        b"From: Priya Nandakumar <priya.nandakumar@example.com>\n"
        b"To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>\n"
        b"Subject: Unknown charset\n"
        b"Content-Type: text/plain; charset=unknown-8bit\n"
        b"\n"
        b"Quarterly review notes.\n",
    )

    message = extract_text.extract_file(path).messages[0]

    assert "Quarterly review notes." in message.text
    assert message.is_empty is False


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


def test_mbox_uses_decoded_headers_and_all_recipients(tmp_path):
    path = tmp_path / "encoded.mbox"
    _write(
        path,
        b"From priya.nandakumar@example.com Mon Dec 14 09:30:00 2026\n"
        + ENCODED_EML_BYTES
        + b"\n",
    )

    message = extract_text.extract_file(path).messages[0]

    assert "Jos\u00e9 Ruiz" in message.text
    assert "From:" in message.text
    assert "To: Mara Chen-Fernandez <mara.chen-fernandez@example.com>" in message.text
    assert "To: Tomas Okonkwo <tomas.okonkwo@example.com>" in message.text
    assert "Bcc: Amara Diallo <amara.diallo@example.com>" in message.text
    assert "Subject: R\u00e9sum\u00e9 of launch notes" in message.text
    assert "=?utf-8?q?" not in message.text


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

    results, failures, skipped = extract_text.extract_folder_with_errors(cleared)

    assert [result.relative_path for result in results] == [
        "message.eml",
        "sub/thread.mbox",
    ]
    assert results[0].format == "eml"
    assert results[1].format == "mbox"
    assert failures == []
    assert [skip.relative_path for skip in skipped] == ["notes.txt"]
    assert "unsupported file type" in skipped[0].reason


def test_folder_separates_skips_from_real_failures(tmp_path):
    cleared = tmp_path / "cleared"
    _write(cleared / "message.eml", EML_BYTES)
    _write(cleared / "notes.txt", b"plain text")
    _write(cleared / "broken.pdf", b"not a PDF")

    results, failures, skipped = extract_text.extract_folder_with_errors(cleared)

    assert [result.relative_path for result in results] == ["message.eml"]
    assert [failure.relative_path for failure in failures] == ["broken.pdf"]
    assert [skip.relative_path for skip in skipped] == ["notes.txt"]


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


def test_main_reports_unsupported_files_as_skipped_without_failing(tmp_path, capsys):
    cleared = tmp_path / "cleared"
    _write(cleared / "message.eml", EML_BYTES)
    _write(cleared / "notes.txt", b"plain text")

    assert extract_text.main(["--cleared-folder", str(cleared)]) == 0
    captured = capsys.readouterr()
    assert "skipped: notes.txt: unsupported file type" in captured.err
    assert "warning:" not in captured.err
    assert '"format": "eml"' in captured.out


def test_main_reports_real_failure_with_nonzero_status(tmp_path, capsys):
    cleared = tmp_path / "cleared"
    _write(cleared / "message.eml", EML_BYTES)
    _write(cleared / "broken.pdf", b"not a PDF")

    assert extract_text.main(["--cleared-folder", str(cleared)]) == 1
    captured = capsys.readouterr()
    assert "warning: could not extract broken.pdf" in captured.err
    assert '"format": "eml"' in captured.out


def test_main_marks_empty_eml_in_json_output(tmp_path, capsys):
    cleared = tmp_path / "cleared"
    _write(cleared / "empty.eml", b"")

    assert extract_text.main(["--cleared-folder", str(cleared)]) == 0
    captured = capsys.readouterr()
    assert '"is_empty": true' in captured.out
