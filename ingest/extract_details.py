"""P4-T2: extract dates, sender, recipients and Bates numbers.

Builds on P3-T2 (``ingest/extract_text.py``), which already decodes and keeps
email headers in the text it extracts. This module turns one extracted text
unit - a ``.eml``/``.mbox`` message, or one page of a digital PDF, or the
OCR-recovered text of a scanned page - into the fields the ``communication``,
``identifier`` and ``participant`` tables store:

* ``communication``: kind, subject, sent_at with sent_at_precision, time_zone,
  document_date and bates_number.
* ``identifier``: the canonical email address of the sender and each
  recipient, deduplicated by ``(type, value)``.
* ``participant``: ``author`` and ``sender`` roles for the ``From`` party, and
  ``to``/``cc``/``bcc`` roles for recipients.

The module is pure and deterministic: it never reads the clock, the network or
a file, so every test runs offline against invented text.

RULE-3 is enforced here, not left to the importer: a missing or unparseable
date, time zone, sender or recipient is reported as ``None`` (stored as SQL
``NULL``), never a placeholder such as ``"unknown"`` or an empty string. A
known sent date is normalized to ISO 8601 (``2026-11-12T09:14:00-05:00``) with
precision ``second`` and its numeric UTC offset kept separately as the time
zone (``-0500``); a message with no date becomes ``sent_at = None`` with
``sent_at_precision = "unknown"``. RULE-4 is respected by keeping the sent
date, the document date (extracted only from non-email documents such as a
scanned note) and any event date mentioned in the body in separate fields.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from email.utils import getaddresses, parsedate_to_datetime

# Header names this module recognizes in extracted text. P3-T2 renders these
# same names for ``.eml``/``.mbox`` messages; PDF pages carry them as the first
# lines of the text layer. ``Sent`` is accepted as an alias for ``Date`` because
# some mail clients use it.
_HEADER_NAMES = (
    "From",
    "To",
    "Cc",
    "Bcc",
    "Reply-To",
    "Subject",
    "Date",
    "Sent",
    "Message-ID",
)

# Headers whose value is a comma-separated address list and which may therefore
# wrap across physical lines in a PDF text layer. Names are lower-case to match
# the normalized header names ``_split_headers_and_body`` produces.
_ADDRESS_HEADERS = frozenset({"from", "to", "cc", "bcc", "reply-to"})

_HEADER_RE = re.compile(
    r"^(From|To|Cc|Bcc|Reply-To|Subject|Date|Sent|Message-ID):[ \t]*(.*)$",
    re.IGNORECASE,
)

# A document date written as "20 NOVEMBER 2026": day, month name, year, on a
# short standalone line near the top of the document.
_DOCUMENT_DATE_RE = re.compile(
    r"^[ \t]*(\d{1,2})[ \t]+([A-Za-z]{3,9})[ \t]+(\d{4})[ \t]*[.,]?[ \t]*$"
)
_DOCUMENT_DATE_TOP_LINES = 10
_HEADER_SEARCH_LINES = 20

# A Bates number: either a "BATES" label followed by a stamp, or a run of two
# or more uppercase letters and then at least four digits, with an optional
# separator. Kept conservative so amounts, times and words are never mistaken
# for a Bates stamp.
_BATES_RE = re.compile(
    r"\bBATES[ \t]*[#:]*[ \t]*([A-Za-z0-9-]+)\b"
    r"|\b([A-Z]{2,}[A-Z0-9]*-?[0-9]{4,})\b"
)

_MONTH_NUMBERS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_EMAIL_KIND = "email"
_LETTER_KIND = "letter"


@dataclass(frozen=True)
class ParsedDetails:
    """The communication, identifier and participant fields of one unit."""

    kind: str  # "email" or "letter"
    subject: str | None
    sent_at: str | None  # ISO 8601 with offset, or None when unknown
    sent_at_precision: str  # "second" or "unknown" (the corpus is full dates)
    time_zone: str | None  # numeric UTC offset such as "-0500"
    document_date: str | None  # ISO "YYYY-MM-DD", emails have no document date
    bates_number: str | None
    sender: str | None  # canonical email address from From, or None
    to: tuple[str, ...]  # canonical recipient addresses, deduplicated in order
    cc: tuple[str, ...]
    bcc: tuple[str, ...]


def _split_headers_and_body(text: str) -> tuple[dict[str, list[str]], str]:
    """Return the located header block as ``{name: [values]}`` plus the body.

    The header block is a run of ``Name: value`` lines near the top of the
    text, found even when leading non-header lines (for example a Bates stamp)
    precede it. A line that matches a known header name starts (or continues)
    a header; a blank line ends the block (the ``.eml``/``.mbox`` rendering has
    one); a non-blank line that is not a known header and is not a wrapped
    continuation of an address header also ends the block and begins the body
    (PDF pages have no blank line between the last header and the body). Any
    leading lines before the header block are kept in the body.
    """
    lines = text.split("\n")
    start = None
    for line_index, line in enumerate(lines[:_HEADER_SEARCH_LINES]):
        if _HEADER_RE.match(line):
            start = line_index
            break
    if start is None:
        return {}, text

    preamble = lines[:start]
    ordered: list[tuple[str, str]] = []
    index = start
    name: str | None = None
    value: str | None = None
    while index < len(lines):
        line = lines[index]
        match = _HEADER_RE.match(line)
        if match:
            if name is not None:
                ordered.append((name, value if value is not None else ""))
            name = match.group(1).lower()
            value = match.group(2)
            index += 1
            continue
        if name is None:
            break
        if line.strip() == "":
            ordered.append((name, value if value is not None else ""))
            name = None
            value = None
            index += 1
            break
        if name in _ADDRESS_HEADERS and (
            line.startswith("<")
            or (value if value is not None else "").rstrip().endswith(",")
        ):
            value = (value if value is not None else "") + " " + line.strip()
            index += 1
            continue
        ordered.append((name, value if value is not None else ""))
        name = None
        value = None
        break
    if name is not None:
        ordered.append((name, value if value is not None else ""))

    headers: dict[str, list[str]] = {}
    for header_name, header_value in ordered:
        headers.setdefault(header_name, []).append(header_value)
    return headers, "\n".join(preamble + lines[index:])


def canonical_email_addresses(value: str) -> tuple[str, ...]:
    """Parse a comma-separated address list into canonical addresses.

    ``Name <address>`` pairs and bare addresses are accepted; each address is
    returned trimmed and lower-case (the form the identifier table's unique
    index expects). Entries without a usable address are dropped, and repeated
    addresses are kept only once in first-seen order. An empty or blank value
    yields an empty tuple.
    """
    if not value or not value.strip():
        return ()
    seen: list[str] = []
    for _display_name, address in getaddresses([value]):
        canonical = address.strip().lower()
        if not canonical or "@" not in canonical:
            continue
        if canonical not in seen:
            seen.append(canonical)
    return tuple(seen)


def parse_sent_date(value: str | None) -> tuple[str | None, str, str | None]:
    """Return ``(sent_at, precision, time_zone)`` for one Date/Sent header.

    A full timestamp is normalized to ISO 8601 (``2026-11-12T09:14:00-05:00``)
    with precision ``second``; its UTC offset becomes the numeric time zone
    (``-0500``). A missing, blank or unparseable value is unknown, not
    guessed: ``(None, "unknown", None)``.
    """
    if value is None or not value.strip():
        return None, "unknown", None
    text = value.strip()
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        parsed = None
    if parsed is None:
        return None, "unknown", None
    offset = parsed.utcoffset()
    if offset is None:
        time_zone = None
    else:
        seconds = int(offset.total_seconds())
        sign = "-" if seconds < 0 else "+"
        seconds = abs(seconds)
        time_zone = f"{sign}{seconds // 3600:02d}{(seconds % 3600) // 60:02d}"
    return parsed.isoformat(), "second", time_zone


def extract_document_date(text: str) -> str | None:
    """Return a standalone ``day MONTH year`` line near the top as ISO date.

    Only non-email documents carry a document date; RULE-4 keeps it separate
    from the sent date. The date must be the whole content of a short line in
    the top lines of the document, so a date mentioned in body prose is not
    mistaken for the document date. A date with an unknown month or invalid
    calendar day is ignored, and more than one distinct candidate near the top
    is ambiguous and yields ``None`` (unknown), never guessed.
    """
    if not text:
        return None
    candidates: list[str] = []
    for line in text.split("\n")[:_DOCUMENT_DATE_TOP_LINES]:
        match = _DOCUMENT_DATE_RE.match(line)
        if match is None:
            continue
        day = int(match.group(1))
        month = _MONTH_NUMBERS.get(match.group(2).lower())
        year = int(match.group(3))
        if month is None:
            continue
        try:
            date(year, month, day)
        except ValueError:
            continue
        value = f"{year:04d}-{month:02d}-{day:02d}"
        if value not in candidates:
            candidates.append(value)
    if len(candidates) != 1:
        return None
    return candidates[0]


def extract_bates_number(text: str) -> str | None:
    """Return the first Bates number in ``text``, or ``None`` when there is none.

    The pattern is conservative: a ``BATES`` label followed by a stamp, or a
    run of two or more uppercase letters followed by at least four digits with
    an optional separator. The stamp is returned as written, trimmed.
    """
    if not text:
        return None
    match = _BATES_RE.search(text)
    if match is None:
        return None
    stamp = match.group(1) if match.group(1) is not None else match.group(2)
    return stamp.strip()


def _email_details(headers: dict[str, list[str]], body: str) -> ParsedDetails:
    """Build the details of one email from its parsed headers and body."""
    sender = None
    from_values = headers.get("from", [])
    if from_values:
        addresses = canonical_email_addresses(from_values[0])
        if addresses:
            sender = addresses[0]

    subject_values = headers.get("subject", [])
    subject = subject_values[0] if subject_values else None

    date_value = None
    for name in ("date", "sent"):
        values = headers.get(name, [])
        if values:
            date_value = values[0]
            break
    sent_at, precision, time_zone = parse_sent_date(date_value)

    return ParsedDetails(
        kind=_EMAIL_KIND,
        subject=subject,
        sent_at=sent_at,
        sent_at_precision=precision,
        time_zone=time_zone,
        document_date=None,
        bates_number=extract_bates_number(body),
        sender=sender,
        to=canonical_email_addresses(", ".join(headers.get("to", []))),
        cc=canonical_email_addresses(", ".join(headers.get("cc", []))),
        bcc=canonical_email_addresses(", ".join(headers.get("bcc", []))),
    )


def _document_details(text: str) -> ParsedDetails:
    """Build the details of a non-email document (for example a scanned note).

    A document has a document date but no sent date, sender address or
    recipients, so those fields are unknown (``None``) rather than guessed.
    """
    return ParsedDetails(
        kind=_LETTER_KIND,
        subject=None,
        sent_at=None,
        sent_at_precision="unknown",
        time_zone=None,
        document_date=extract_document_date(text),
        bates_number=extract_bates_number(text),
        sender=None,
        to=(),
        cc=(),
        bcc=(),
    )


def parse_details(text: str) -> ParsedDetails | None:
    """Parse one extracted text unit into its communication details.

    A unit whose text carries a recognized email header block is an email; its
    headers are parsed into subject, sent date, time zone, sender and
    recipients. Any other non-empty text is treated as a document with only a
    document date and Bates number to recover. Blank text yields ``None``
    (nothing to store).
    """
    if not text or not text.strip():
        return None
    headers, body = _split_headers_and_body(text)
    if headers:
        return _email_details(headers, body)
    return _document_details(text)
