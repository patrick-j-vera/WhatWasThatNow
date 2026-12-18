"""P3-T2: extract text from digital PDFs and email files, page by page.

The owner's cleared folder (RULE-10) may contain digital PDFs (text-layer
PDFs, for example an email exported to PDF) and email files (RFC 5322 ``.eml``
messages and ``.mbox`` containers). This module reads each file strictly
read-only (RULE-1) and extracts its text:

* Digital PDFs are read page by page with ``pypdfium2``. A page with no text
  layer, or only a machine-readable stamp, yields its text and is reported as
  ``needs_ocr`` so P4 can OCR it; this module never guesses the words on an
  image-only page.
* ``.eml`` files are parsed with the standard ``email`` module into one
  message, with headers decoded and HTML bodies converted to plain text.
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
import email.policy
import json
import mailbox
import os
import sys
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

import pypdfium2 as pdfium

PDF_SUFFIX = ".pdf"
EML_SUFFIX = ".eml"
MBOX_SUFFIX = ".mbox"
SUPPORTED_SUFFIXES = (PDF_SUFFIX, EML_SUFFIX, MBOX_SUFFIX)

# A page whose text layer is shorter than this is treated as a scan carrying
# only a stamp or header overlay, not as a digital page.
_MIN_TEXT_LAYER_CHARS = 20

# Headers kept in extracted email text; P4-T2 later turns these into fields.
_EMAIL_HEADERS = (
    "From",
    "To",
    "Cc",
    "Bcc",
    "Reply-To",
    "Subject",
    "Date",
    "Message-ID",
)


@dataclass(frozen=True)
class PageText:
    """Text extracted from one page of a digital PDF."""

    page_number: int  # 1-based page number within the PDF
    text: str
    needs_ocr: bool  # True when the page has no usable text layer (P4 will OCR it)


@dataclass(frozen=True)
class MessageText:
    """Text extracted from one email message inside an ``.eml``/``.mbox`` file."""

    message_index: int  # 1-based position within the file
    text: str
    is_empty: bool  # True when the message produced no extractable text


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


@dataclass(frozen=True)
class ExtractionSkip:
    """One file deliberately skipped because P3-T2 does not extract its type."""

    relative_path: str
    reason: str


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


def _unsupported_reason(suffix: str) -> str:
    """Return the reason a file type is skipped rather than extracted."""
    return (
        f"unsupported file type: {suffix or '(no suffix)'} "
        f"(P3-T2 extracts {PDF_SUFFIX}, {EML_SUFFIX} and {MBOX_SUFFIX} files)"
    )


def default_cleared_folder() -> Path:
    """Return the repo's default cleared folder (the gitignored ``cleared/``)."""
    return Path(__file__).resolve().parent.parent / "cleared"


def extract_pdf(data: bytes) -> tuple[PageText, ...]:
    """Extract text page by page from an in-memory digital PDF.

    ``data`` is the complete PDF bytes, so the caller opens the original
    read-only and the PDF reader never touches the file on disk. Each page is
    returned in order. A page with no text layer, or with too little text to
    be a digital page, is marked ``needs_ocr`` rather than given guessed text.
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
                    needs_ocr=sum(
                        1 for character in text if not character.isspace()
                    )
                    < _MIN_TEXT_LAYER_CHARS,
                )
            )
        return tuple(pages)
    finally:
        pdf.close()


class _HTMLTextExtractor(HTMLParser):
    """Collect visible text from an HTML body, dropping markup and scripts."""

    _BLOCK_TAGS = frozenset(
        {
            "address",
            "article",
            "blockquote",
            "div",
            "dl",
            "dt",
            "dd",
            "fieldset",
            "figcaption",
            "figure",
            "footer",
            "form",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "header",
            "hr",
            "li",
            "main",
            "nav",
            "ol",
            "p",
            "pre",
            "section",
            "table",
            "tbody",
            "td",
            "tfoot",
            "th",
            "thead",
            "tr",
            "ul",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag, attrs) -> None:
        tag = tag.lower()
        if tag in ("script", "style"):
            self._ignored_depth += 1
        elif tag == "br":
            self._chunks.append("\n")
        elif tag in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_startendtag(self, tag, attrs) -> None:
        if tag.lower() == "br":
            self._chunks.append("\n")
        elif tag.lower() in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag) -> None:
        tag = tag.lower()
        if tag in ("script", "style"):
            if self._ignored_depth:
                self._ignored_depth -= 1
        elif tag in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data) -> None:
        if not self._ignored_depth:
            self._chunks.append(data)

    def text(self) -> str:
        """Return the visible text with block boundaries as line breaks."""
        text = _normalize_newlines("".join(self._chunks))
        lines = (line.strip() for line in text.splitlines())
        return "\n".join(line for line in lines if line)


def _html_to_text(markup: str) -> str:
    """Convert an HTML email body to plain text without its markup."""
    parser = _HTMLTextExtractor()
    parser.feed(markup)
    parser.close()
    return parser.text()


def _decode_part_payload(part) -> str:
    """Return the decoded text of one non-multipart email part."""
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    if isinstance(payload, str):
        return _normalize_newlines(payload)
    charset = part.get_content_charset() or "utf-8"
    try:
        decoded = payload.decode(charset, errors="replace")
    except LookupError:
        decoded = payload.decode("utf-8", errors="replace")
    return _normalize_newlines(decoded)


def _is_attachment(part) -> bool:
    """Return True when ``part`` is an attachment rather than the body."""
    return (
        part.get_content_disposition() == "attachment"
        or part.get_filename() is not None
    )


def _iter_inline_parts(part):
    """Yield the inline (non-attachment, non-message) parts of ``part``.

    Recursion stops at an attachment so the inner body of an attached
    forwarded ``message/rfc822`` never leaks into the outer message body.
    """
    if not part.is_multipart():
        yield part
        return
    payload = part.get_payload()
    if not isinstance(payload, list):
        return
    for child in payload:
        if _is_attachment(child):
            continue
        if child.get_content_type().lower().startswith("message/"):
            continue
        yield child
        yield from _iter_inline_parts(child)


def _message_body_text(message) -> str:
    """Return the first text/plain (else text/html) body as plain text.

    An HTML-only body is converted to plain text so later quotes and search
    never carry markup. Empty or whitespace-only parts are skipped so a blank
    plain alternative never hides a real HTML body, and attached files are
    skipped so attachment text is never reported as the message body. A
    message with no non-empty inline text part returns ``""``; nothing is
    guessed for it.
    """
    for content_type in ("text/plain", "text/html"):
        for part in _iter_inline_parts(message):
            if part.is_multipart():
                continue
            if part.get_content_type().lower() != content_type:
                continue
            text = _decode_part_payload(part)
            if content_type == "text/html":
                text = _html_to_text(text)
            if text.strip():
                return text
    return ""


def _message_text(message, body: str) -> str:
    """Render one email message as header lines followed by its body text."""
    lines: list[str] = []
    for header in _EMAIL_HEADERS:
        for value in message.get_all(header, []):
            if value is not None:
                lines.append(f"{header}: {value}")
    if body:
        if lines:
            lines.append("")
        lines.append(body)
    return "\n".join(lines)


def _message_text_entry(message_index: int, message) -> MessageText:
    body = _message_body_text(message)
    return MessageText(
        message_index=message_index,
        text=_message_text(message, body),
        is_empty=not body.strip(),
    )


def _parse_message(data: bytes):
    """Parse RFC 5322 bytes with the modern policy so headers are decoded."""
    return email.message_from_bytes(data, policy=email.policy.default)


def _mbox_message_factory(file):
    """Parse one mbox entry with the same policy as ``.eml`` files."""
    return _parse_message(file.read())


def _has_recognized_header(message) -> bool:
    """Return True when ``message`` carries at least one header we keep."""
    return any(message.get_all(header) for header in _EMAIL_HEADERS)


def extract_eml(data: bytes) -> tuple[MessageText, ...]:
    """Extract the single message inside an in-memory ``.eml`` file.

    Raises ``ValueError`` when a non-empty file carries no recognized email
    header, so arbitrary bytes are reported as a failure instead of being
    passed downstream as message text.
    """
    message = _parse_message(data)
    if data.strip() and not _has_recognized_header(message):
        raise ValueError("not an email message: no recognized headers")
    return (_message_text_entry(1, message),)


def extract_mbox(path: Path) -> tuple[MessageText, ...]:
    """Extract every message inside an ``.mbox`` file, in file order.

    The mailbox is opened for reading only and only iterated, never flushed, so
    the original is not modified.
    """
    box = mailbox.mbox(
        str(path), factory=_mbox_message_factory, create=False
    )
    try:
        return tuple(
            _message_text_entry(index, message)
            for index, message in enumerate(box, start=1)
        )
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
        return FileExtraction(
            relative_path=rel,
            format="pdf",
            pages=extract_pdf(path.read_bytes()),
        )
    if suffix == EML_SUFFIX:
        return FileExtraction(
            relative_path=rel,
            format="eml",
            messages=extract_eml(path.read_bytes()),
        )
    if suffix == MBOX_SUFFIX:
        return FileExtraction(
            relative_path=rel,
            format="mbox",
            messages=extract_mbox(path),
        )
    raise ValueError(_unsupported_reason(suffix))


def extract_folder_with_errors(
    cleared_folder: str | Path,
) -> tuple[
    list[FileExtraction],
    list[ExtractionFailure],
    list[ExtractionSkip],
]:
    """Extract text from every supported file inside ``cleared_folder``.

    Only paths under the configured folder are ever opened. Symbolic links are
    skipped so a link cannot direct the reader outside the cleared folder.
    Results are returned in deterministic, lexicographic order by the
    folder-relative path.

    A file whose type P3-T2 does not handle is collected as an
    ``ExtractionSkip`` and does not count as an error. A supported file that
    cannot be extracted (unreadable or malformed) is collected as an
    ``ExtractionFailure``; either way the rest of the folder is still
    processed, so one bad file never discards the work for every other file.
    The folder and the files it contains are never modified.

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
    skipped: list[ExtractionSkip] = []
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
                suffix = path.suffix.lower()
                if suffix not in SUPPORTED_SUFFIXES:
                    skipped.append(
                        ExtractionSkip(
                            relative_path=relative_path,
                            reason=_unsupported_reason(suffix),
                        )
                    )
                    continue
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
    skipped.sort(key=lambda skip: skip.relative_path)
    return results, failures, skipped


def extract_folder(cleared_folder: str | Path) -> list[FileExtraction]:
    """Extract text from every supported file inside ``cleared_folder``.

    Returns only the successful extractions. Use
    ``extract_folder_with_errors`` when skipped or failed files matter.
    """
    results, _, _ = extract_folder_with_errors(cleared_folder)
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
            {
                "message_index": message.message_index,
                "text": message.text,
                "is_empty": message.is_empty,
            }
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
        results, failures, skipped = extract_folder_with_errors(
            args.cleared_folder
        )
    except NotADirectoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for result in results:
        print(json.dumps(_extraction_to_dict(result), sort_keys=True))
    for skip in skipped:
        print(
            f"skipped: {skip.relative_path}: {skip.reason}",
            file=sys.stderr,
        )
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
