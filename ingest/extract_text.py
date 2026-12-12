"""P3-T2: extract text from digital PDFs and email files, page by page.

The owner's cleared folder (RULE-10) may contain digital PDFs (text-layer
PDFs, for example an email exported to PDF) and email files (RFC 5322 ``.eml``
messages and ``.mbox`` containers). This module reads each file strictly
read-only (RULE-1) and extracts its text:

* Digital PDFs are read page by page with ``pypdfium2``. A page whose PDF has
  no text layer yields empty text and is reported as ``needs_ocr`` so P4 can
  OCR it; this module never guesses the words on an image-only page.
* ``.eml`` files are parsed with the standard ``email`` module into one
  message.
* ``.mbox`` files are parsed with the standard ``mailbox`` module into one
  message per entry.

The originals are never modified. PDF and ``.eml`` files are read into memory
and parsed there, and ``.mbox`` files are only iterated, never flushed or
written. Like the P3-T1 fingerprint step, this module never opens anything
outside the configured cleared folder, skips symbolic links, and reports files
it could not extract instead of dropping them silently.
"""

from __future__ import annotations

import argparse
import email
import json
import mailbox
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium

PDF_SUFFIX = ".pdf"
EML_SUFFIX = ".eml"
MBOX_SUFFIX = ".mbox"

# Headers kept in extracted email text; P4-T2 later turns these into fields.
_EMAIL_HEADERS = ("From", "To", "Cc", "Subject", "Date")


@dataclass(frozen=True)
class PageText:
    """Text extracted from one page of a digital PDF."""

    page_number: int  # 1-based page number within the PDF
    text: str
    needs_ocr: bool  # True when the page has no text layer (P4 will OCR it)


@dataclass(frozen=True)
class MessageText:
    """Text extracted from one email message inside an ``.eml``/``.mbox`` file."""

    message_index: int  # 1-based position within the file
    text: str


@dataclass(frozen=True)
class FileExtraction:
    """Text extracted from one cleared-folder file."""

    relative_path: str
    format: str  # "pdf", "eml", or "mbox"
    pages: tuple[PageText, ...] = ()
    messages: tuple[MessageText, ...] = ()


@dataclass(frozen=True)
class ExtractionFailure:
    """One file that could not be extracted, with the reason."""

    relative_path: str
    error: str


def _normalize_newlines(text: str) -> str:
    """Return ``text`` with every line ending normalized to ``\\n``.

    ``pypdfium2`` reports line breaks as ``\\r\\n`` on some platforms; email
    bodies may carry either ending. Normalizing keeps extracted text
    deterministic across platforms without changing any word.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _relative_path(path: Path, folder: Path) -> str:
    """Return ``path`` relative to ``folder`` as a POSIX path."""
    return path.relative_to(folder).as_posix()


def default_cleared_folder() -> Path:
    """Return the repo's default cleared folder (the gitignored ``cleared/``)."""
    return Path(__file__).resolve().parent.parent / "cleared"


def extract_pdf(data: bytes) -> tuple[PageText, ...]:
    """Extract text page by page from an in-memory digital PDF.

    ``data`` is the complete PDF bytes, so the caller opens the original
    read-only and the PDF reader never touches the file on disk. Each page is
    returned in order. A page with no extractable text is marked
    ``needs_ocr`` rather than given guessed text.
    """
    pdf = pdfium.PdfDocument(data)
    try:
        pages: list[PageText] = []
        for page_number, page in enumerate(pdf, start=1):
            try:
                textpage = page.get_textpage()
                try:
                    raw = textpage.get_text_range()
                finally:
                    textpage.close()
            finally:
                page.close()
            text = _normalize_newlines(raw)
            pages.append(
                PageText(
                    page_number=page_number,
                    text=text,
                    needs_ocr=not text.strip(),
                )
            )
        return tuple(pages)
    finally:
        pdf.close()


def _decode_part_payload(part) -> str:
    """Return the decoded text of one non-multipart email part."""
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    if isinstance(payload, str):
        return _normalize_newlines(payload)
    charset = part.get_content_charset() or "utf-8"
    return _normalize_newlines(payload.decode(charset, errors="replace"))


def _message_body_text(message) -> str:
    """Return the first text/plain (else text/html) body of an email message.

    A message with no text part returns ``""``; nothing is guessed for it.
    """
    for content_type in ("text/plain", "text/html"):
        for part in message.walk():
            if part.is_multipart():
                continue
            if part.get_content_type().lower() == content_type:
                return _decode_part_payload(part)
    return ""


def _message_text(message) -> str:
    """Render one email message as header lines followed by its body text."""
    lines: list[str] = []
    for header in _EMAIL_HEADERS:
        value = message.get(header)
        if value is not None:
            lines.append(f"{header}: {value}")
    body = _message_body_text(message)
    if body:
        if lines:
            lines.append("")
        lines.append(body)
    return "\n".join(lines)


def extract_eml(data: bytes) -> tuple[MessageText, ...]:
    """Extract the single message inside an in-memory ``.eml`` file."""
    message = email.message_from_bytes(data)
    return (MessageText(message_index=1, text=_message_text(message)),)


def extract_mbox(path: Path) -> tuple[MessageText, ...]:
    """Extract every message inside an ``.mbox`` file, in file order.

    The mailbox is opened for reading only and only iterated, never flushed, so
    the original is not modified.
    """
    box = mailbox.mbox(str(path), create=False)
    try:
        messages: list[MessageText] = []
        for index, message in enumerate(box, start=1):
            messages.append(
                MessageText(message_index=index, text=_message_text(message))
            )
        return tuple(messages)
    finally:
        box.close()


def extract_file(path: Path, relative_path: str | None = None) -> FileExtraction:
    """Extract text from one cleared-folder file, dispatching on its suffix.

    Raises ``ValueError`` for a file type P3-T2 does not extract, and lets the
    reader's own errors (such as ``OSError`` or ``pypdfium2.PdfiumError``)
    propagate so the caller can report them.
    """
    rel = relative_path if relative_path is not None else path.as_posix()
    suffix = path.suffix.lower()
    if suffix == PDF_SUFFIX:
        return FileExtraction(relative_path=rel, format="pdf", pages=extract_pdf(path.read_bytes()))
    if suffix == EML_SUFFIX:
        return FileExtraction(relative_path=rel, format="eml", messages=extract_eml(path.read_bytes()))
    if suffix == MBOX_SUFFIX:
        return FileExtraction(relative_path=rel, format="mbox", messages=extract_mbox(path))
    raise ValueError(
        f"unsupported file type: {suffix or '(no suffix)'} "
        f"(P3-T2 extracts {PDF_SUFFIX}, {EML_SUFFIX} and {MBOX_SUFFIX} files)"
    )


def extract_folder_with_errors(
    cleared_folder: str | Path,
) -> tuple[list[FileExtraction], list[ExtractionFailure]]:
    """Extract text from every supported file inside ``cleared_folder``.

    Only paths under the configured folder are ever opened. Symbolic links are
    skipped so a link cannot direct the reader outside the cleared folder.
    Results are returned in deterministic, lexicographic order by the
    folder-relative path.

    A file that cannot be extracted (unreadable, unsupported type, malformed)
    is collected as an ``ExtractionFailure`` and the rest of the folder is
    still processed, so one bad file never discards the work for every other
    file. The folder and the files it contains are never modified.

    Raises ``NotADirectoryError`` when ``cleared_folder`` is missing or is not
    a directory, so a configuration mistake is never mistaken for an empty
    folder.
    """
    folder = Path(cleared_folder)
    if not folder.is_dir():
        raise NotADirectoryError(
            f"cleared folder does not exist or is not a directory: {folder}"
        )
    results: list[FileExtraction] = []
    failures: list[ExtractionFailure] = []
    pending = [folder]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError as exc:
            failures.append(
                ExtractionFailure(
                    relative_path=_relative_path(directory, folder),
                    error=str(exc),
                )
            )
            continue
        subdirectories: list[Path] = []
        for entry in entries:
            path = Path(entry.path)
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    subdirectories.append(path)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                relative_path = _relative_path(path, folder)
                try:
                    results.append(extract_file(path, relative_path))
                except Exception as exc:  # noqa: BLE001 - report and continue
                    failures.append(
                        ExtractionFailure(relative_path=relative_path, error=str(exc))
                    )
            except OSError as exc:
                failures.append(
                    ExtractionFailure(
                        relative_path=_relative_path(path, folder),
                        error=str(exc),
                    )
                )
        pending.extend(subdirectories)
    results.sort(key=lambda result: result.relative_path)
    failures.sort(key=lambda failure: failure.relative_path)
    return results, failures


def extract_folder(cleared_folder: str | Path) -> list[FileExtraction]:
    """Extract text from every supported file inside ``cleared_folder``.

    Returns only the successful extractions. Use
    ``extract_folder_with_errors`` when the failed files matter.
    """
    results, _ = extract_folder_with_errors(cleared_folder)
    return results


def _extraction_to_dict(extraction: FileExtraction) -> dict:
    """Serialize one extraction to a plain dict for the JSON CLI output."""
    data: dict = {
        "relative_path": extraction.relative_path,
        "format": extraction.format,
    }
    if extraction.pages:
        data["pages"] = [
            {
                "page_number": page.page_number,
                "text": page.text,
                "needs_ocr": page.needs_ocr,
            }
            for page in extraction.pages
        ]
    if extraction.messages:
        data["messages"] = [
            {"message_index": message.message_index, "text": message.text}
            for message in extraction.messages
        ]
    return data


def main(argv=None) -> int:
    """Extract text from the cleared folder and print one JSON line per file."""
    parser = argparse.ArgumentParser(
        description="Extract text from cleared-folder PDFs and email files (P3-T2).",
    )
    parser.add_argument(
        "--cleared-folder",
        type=Path,
        default=default_cleared_folder(),
        help="folder to scan (default: the repo's gitignored cleared/ folder)",
    )
    args = parser.parse_args(argv)
    try:
        results, failures = extract_folder_with_errors(args.cleared_folder)
    except NotADirectoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for result in results:
        print(json.dumps(_extraction_to_dict(result), sort_keys=True))
    for failure in failures:
        print(
            f"warning: could not extract {failure.relative_path}: {failure.error}",
            file=sys.stderr,
        )
    if failures:
        print(f"{len(failures)} file(s) could not be extracted:", file=sys.stderr)
        for failure in failures:
            print(f"  {failure.relative_path}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
