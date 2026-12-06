"""Generate the invented WhatWasThatNow sample corpus.

This script builds the whole ``data/sample/`` corpus with nothing but the
Python standard library. It is deliberately deterministic: it never reads the
clock, the environment, the machine name or any random source, so running it
twice on a clean tree produces byte-identical files.

The corpus is invented from scratch. People, organizations, product names,
dates and events are fictional; every email domain is a reserved example
domain (example.com, example.org or example.net) and no real company, person,
address, phone number or account number appears.

PDFs are simple, uncompressed PDF 1.4 files:

* Text emails use the base-14 Helvetica font and one logical record per page.
  A thread PDF holds several emails, one per page, and later emails carry
  quoted copies of earlier ones.
* The scanned page is an image-only page: a monochrome bitmap emitted as an
  ImageMask image XObject with no font resource and no text-showing operator,
  so no text layer can be extracted from it.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Sequence, Tuple

# ---------------------------------------------------------------------------
# Reviewed safety rules
# ---------------------------------------------------------------------------

# Every address in the corpus must use one of these reserved domains.
RESERVED_DOMAINS = frozenset({"example.com", "example.org", "example.net"})

# An explicit, reviewed list of real-world strings that must never appear in
# the corpus. The list names well-known companies, products and public figures
# as whole substrings so a stray mention is caught before it is committed.
FORBIDDEN_STRINGS: Tuple[str, ...] = (
    "google",
    "gmail",
    "microsoft",
    "outlook",
    "hotmail",
    "yahoo",
    "amazon",
    "apple",
    "icloud",
    "facebook",
    "meta.com",
    "instagram",
    "whatsapp",
    "openai",
    "anthropic",
    "chatgpt",
    "claude.ai",
    "tesla",
    "spacex",
    "boston dynamics",
    "dhl",
    "fedex",
    "ups.com",
    "usps",
    "deloitte",
    "accenture",
    "kpmg",
    "pwc",
    "mckinsey",
    "protonmail",
    "aol.com",
    "live.com",
    "msn.com",
    "elon musk",
    "jeff bezos",
    "bill gates",
    "tim cook",
    "sundar pichai",
    "sam altman",
)

# ---------------------------------------------------------------------------
# Email and corpus data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Email:
    """One invented email record.

    ``body`` is the text the author wrote; ``quoted`` is the quoted reply text
    shown below it, already prefixed with ``"> "`` on every line. Keeping the
    two apart is what lets later phases (and the tests here) tell the author's
    own words from quoted material.
    """

    from_address: str
    to: Tuple[str, ...]
    cc: Tuple[str, ...]
    subject: str
    date: str
    body: Tuple[str, ...]
    quoted: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CorpusFile:
    """One PDF file in the corpus and what it demonstrates."""

    name: str
    kind: str  # "single", "thread" or "scan"
    description: str
    emails: Tuple[Email, ...] = ()


@dataclass(frozen=True)
class Person:
    """One invented person and the identifiers they can be reached by.

    ``primary_email`` is the address used on most messages; ``other_emails``
    holds any additional addresses that later phases must notice belong to the
    same person. ``phone`` is an optional phone number in the fictional 555
    range. Headers are rendered from these identifiers, never typed by hand
    twice, so the corpus, the README and the tests share one source of truth.
    """

    name: str
    primary_email: str
    other_emails: Tuple[str, ...] = ()
    phone: str = ""

    def header(self, email: str | None = None) -> str:
        """Return a ``Name <address>`` header for one of this person's emails."""
        return f"{self.name} <{email or self.primary_email}>"

    @property
    def primary_header(self) -> str:
        return self.header()

    @property
    def all_emails(self) -> Tuple[str, ...]:
        return (self.primary_email, *self.other_emails)


def _display_name(address: str) -> str:
    """Return the human name part of a ``Name <address>`` header field."""
    return address.split(" <")[0]


def quote_of(email: Email) -> Tuple[str, ...]:
    """Return the quoted-reply block a later email carries for ``email``."""
    lines = [
        "> On " + email.date + ", " + _display_name(email.from_address) + " wrote:",
        ">",
    ]
    lines.extend("> " + line for line in email.body)
    return tuple(lines)


# ---------------------------------------------------------------------------
# Invented people and organizations
# ---------------------------------------------------------------------------
#
# Harborlight Robotics uses example.com, its supplier Fieldstone Logistics uses
# example.org, and the outside reviewer Marigold Consulting uses example.net.
# Priya also holds a second example.net address, so a domain alone never
# identifies the organization or the person behind an identifier.

PRIYA_PERSON = Person(
    name="Priya Nandakumar",
    primary_email="priya.nandakumar@example.com",
    other_emails=("priya.nandakumar@example.net",),
    phone="+1 555 010 0182",
)
MARA_PERSON = Person(
    name="Mara Chen-Fernandez",
    primary_email="mara.chen-fernandez@example.com",
)
TOMAS_PERSON = Person(
    name="Tomas Okonkwo",
    primary_email="tomas.okonkwo@example.com",
)
AMARA_PERSON = Person(
    name="Amara Diallo",
    primary_email="amara.diallo@example.com",
)
LENA_PERSON = Person(
    name="Lena Ruiz",
    primary_email="lena.ruiz@example.com",
)
DIEGO_PERSON = Person(
    name="Diego Santos",
    primary_email="diego.santos@example.org",
)
SAM_PERSON = Person(
    name="Sam Whitfield",
    primary_email="sam.whitfield@example.net",
)

PEOPLE: Tuple[Person, ...] = (
    PRIYA_PERSON,
    MARA_PERSON,
    TOMAS_PERSON,
    AMARA_PERSON,
    LENA_PERSON,
    DIEGO_PERSON,
    SAM_PERSON,
)

# The P1-T2 features: one person with two addresses and a phone number, and
# one recipient added late to the four-email thread.
TWO_ADDRESS_PERSON = PRIYA_PERSON
LATE_RECIPIENT = AMARA_PERSON

# Header strings rendered from the people data, used inside the email records
# below. PRIYA_ALT is the two-address person's second address; it appears in
# its own emails and never in the same header as the primary address.
PRIYA = PRIYA_PERSON.primary_header
PRIYA_ALT = PRIYA_PERSON.header(PRIYA_PERSON.other_emails[0])
MARA = MARA_PERSON.primary_header
TOMAS = TOMAS_PERSON.primary_header
AMARA = AMARA_PERSON.primary_header
LENA = LENA_PERSON.primary_header
DIEGO = DIEGO_PERSON.primary_header
SAM = SAM_PERSON.primary_header


def _single(name: str, description: str, email: Email) -> CorpusFile:
    return CorpusFile(
        name=name, kind="single", description=description, emails=(email,)
    )


# --- The four-email thread, one PDF ----------------------------------------

_thread_email_1 = Email(
    from_address=PRIYA,
    to=(MARA, TOMAS),
    cc=(),
    subject="Porter launch schedule - battery status",
    date="Thu, 12 Nov 2026 09:14:00 -0500",
    body=(
        "Before tomorrow's launch review I need the current battery status.",
        "Has the Fieldstone pack passed inspection, and are all forty units on site?",
        "If anything is still in transit, tell me the revised date today.",
    ),
)

_thread_email_2 = Email(
    from_address=MARA,
    to=(PRIYA,),
    cc=(TOMAS,),
    subject="Re: Porter launch schedule - battery status",
    date="Thu, 12 Nov 2026 10:02:00 -0500",
    body=(
        "Bench validation passed this morning on the first twelve packs.",
        "The shipment from Fieldstone has not reached the dock, so the remaining "
        "packs are not on site.",
        "I cannot clear the full battery set until the truck arrives.",
    ),
    quoted=quote_of(_thread_email_1),
)

_thread_email_3 = Email(
    from_address=TOMAS,
    to=(PRIYA, MARA),
    cc=(),
    subject="Re: Porter launch schedule - battery status",
    date="Thu, 12 Nov 2026 11:45:00 -0500",
    body=(
        "Fieldstone confirms the truck left the depot late last night.",
        "The driver expects to arrive Monday 16 November, not before.",
        "That moves the launch review and the pilot date out by four days.",
    ),
    quoted=quote_of(_thread_email_2),
)

_thread_email_4 = Email(
    from_address=PRIYA,
    to=(MARA, TOMAS),
    cc=(AMARA,),
    subject="Re: Porter launch schedule - battery status",
    date="Thu, 12 Nov 2026 13:20:00 -0500",
    body=(
        "Understood. I will move the launch review to Monday afternoon after "
        "the truck arrives.",
        "The pilot stays on hold until Mara clears the full battery set.",
    ),
    quoted=quote_of(_thread_email_3),
)

THREAD_EMAILS: Tuple[Email, ...] = (
    _thread_email_1,
    _thread_email_2,
    _thread_email_3,
    _thread_email_4,
)

# --- The standalone single-email records -----------------------------------

_email_redlines = Email(
    from_address=LENA,
    to=(PRIYA,),
    cc=(),
    subject="Fieldstone supply agreement - redlines",
    date="Wed, 11 Nov 2026 16:05:00 -0500",
    body=(
        "Attached are my redlines on the Fieldstone supply agreement.",
        "I flagged the late-delivery remedy in clause 7; it is too weak for a "
        "launch-critical part.",
        "Please review before we send it back.",
    ),
)

_email_redlines_reply = Email(
    from_address=PRIYA,
    to=(LENA,),
    cc=(),
    subject="Re: Fieldstone supply agreement - redlines",
    date="Thu, 12 Nov 2026 08:31:00 -0500",
    body=(
        "Agreed on clause 7. I want a per-day credit for any delivery slip.",
        "Can you also check clause 12 on inspection rights before Monday?",
    ),
    quoted=quote_of(_email_redlines),
)

_email_launch_review_draft = Email(
    from_address=SAM,
    to=(PRIYA_ALT,),
    cc=(),
    subject="Launch review draft",
    date="Fri, 13 Nov 2026 09:22:00 -0500",
    body=(
        "My launch review draft is ready for your comments.",
        "The main risk I see is the single battery supplier, which is a "
        "concentration risk for the pilot.",
        "I also noted that the pilot date depends on the pack inspection.",
    ),
)

_email_budget_overage = Email(
    from_address=AMARA,
    to=(PRIYA_ALT,),
    cc=(),
    subject="Launch budget - battery overage",
    date="Mon, 16 Nov 2026 10:11:00 -0500",
    body=(
        "The battery line is now over budget by $4,800 because of the expedited truck.",
        "I need a short note on the cause before I close November's books.",
    ),
)

_email_shipment = Email(
    from_address=DIEGO,
    to=(TOMAS,),
    cc=(),
    subject="Battery shipment confirmation",
    date="Mon, 16 Nov 2026 11:03:00 -0500",
    body=(
        "Confirmed: the truck with the forty battery packs will reach your dock "
        "today by 14:00.",
        "The driver will call your receiving line when he is fifteen minutes out.",
    ),
)

_email_shipment_reply = Email(
    from_address=TOMAS,
    to=(DIEGO,),
    cc=(),
    subject="Re: Battery shipment confirmation",
    date="Mon, 16 Nov 2026 11:47:00 -0500",
    body=(
        "Thanks. Receiving will have a crew at the dock from 13:30.",
        "Please have the driver hand over the signed packing slip at the gate.",
    ),
    quoted=quote_of(_email_shipment),
)

_email_inspection_plan = Email(
    from_address=MARA,
    to=(TOMAS, PRIYA),
    cc=(),
    subject="Battery pack inspection - Monday",
    date="Mon, 16 Nov 2026 12:30:00 -0500",
    body=(
        "Once the truck is unloaded I will inspect all forty packs before "
        "close of day.",
        "The pilot cannot start until every pack passes the bench check.",
    ),
)

_email_new_date = Email(
    from_address=PRIYA,
    to=(MARA, TOMAS),
    cc=(AMARA, LENA),
    subject="Porter pilot - new date",
    date="Tue, 17 Nov 2026 09:05:00 -0500",
    body=(
        "With the packs on site, the pilot is set for Monday 23 November.",
        "Mara will confirm the inspection result first; nothing ships to the "
        "test site before that.",
        "",
        "--",
        PRIYA_PERSON.name,
        PRIYA_PERSON.phone,
    ),
)

_email_invoice = Email(
    from_address=LENA,
    to=(AMARA,),
    cc=(),
    subject="Retainer invoice - November",
    date="Tue, 17 Nov 2026 14:20:00 -0500",
    body=(
        "Here is my November retainer invoice for the supply agreement work.",
        "The total is $6,000 and it is due in thirty days.",
    ),
)

_email_invoice_reply = Email(
    from_address=AMARA,
    to=(LENA,),
    cc=(),
    subject="Re: Retainer invoice - November",
    date="Wed, 18 Nov 2026 09:00:00 -0500",
    body=("Approved. Payment will go out with the next weekly batch on Friday.",),
    quoted=quote_of(_email_invoice),
)

_email_final_notes = Email(
    from_address=SAM,
    to=(PRIYA,),
    cc=(),
    subject="Launch review - final notes",
    date="Wed, 18 Nov 2026 15:45:00 -0500",
    body=(
        "Final notes attached. My recommendation is to start the pilot only "
        "after the battery inspection is signed off.",
        "I would also add a second supplier before the next order.",
    ),
)

_email_test_results = Email(
    from_address=MARA,
    to=(PRIYA,),
    cc=(),
    subject="Battery pack test results",
    date="Thu, 19 Nov 2026 10:10:00 -0500",
    body=(
        "Thirty-nine of the forty packs passed the bench check.",
        "Pack 27 failed the charge cycle and is quarantined; I am re-running "
        "it tomorrow.",
    ),
)

# --- The genuine duplicate: the same email appears twice, byte-identical ----

_email_status_call = Email(
    from_address=PRIYA,
    to=(LENA,),
    cc=(),
    subject="Friday status call",
    date="Thu, 19 Nov 2026 16:30:00 -0500",
    body=(
        "Agenda for Friday's call: clause 7 remedy, the pack 27 quarantine, "
        "and the 23 November pilot date.",
        "Please bring your redline summary.",
    ),
)

DUPLICATE_PDF_A = "email-13-status-call-agenda-a.pdf"
DUPLICATE_PDF_B = "email-13-status-call-agenda-b.pdf"

# --- The altered quote: same email twice, second copy changes quoted text ---

_email_forward_a = Email(
    from_address=TOMAS,
    to=(AMARA,),
    cc=(),
    subject="Fwd: Battery shipment confirmation",
    date="Mon, 16 Nov 2026 13:05:00 -0500",
    body=(
        "For the budget file: the packs are due at the dock today.",
        "The overage is the expedited truck, not the pack price.",
    ),
    quoted=quote_of(_email_shipment),
)

_email_forward_b = Email(
    from_address=TOMAS,
    to=(AMARA,),
    cc=(),
    subject="Fwd: Battery shipment confirmation",
    date="Mon, 16 Nov 2026 13:05:00 -0500",
    body=(
        "For the budget file: the packs are due at the dock today.",
        "The overage is the expedited truck, not the pack price.",
    ),
    quoted=(
        "> On Mon, 16 Nov 2026 11:03:00 -0500, Diego Santos wrote:",
        ">",
        "> Confirmed: the truck with the forty battery packs will reach your dock "
        "on Monday by 14:00.",
        "> The driver will call your receiving line when he is an hour out.",
    ),
)

ALTERED_PDF_A = "email-14-forward-shipment-a.pdf"
ALTERED_PDF_B = "email-14-forward-shipment-b.pdf"

# --- The scanned page: image-only, no text layer ----------------------------

SCAN_PDF = "scan-launch-readiness-note.pdf"

SCAN_LINES: Tuple[str, ...] = (
    "MARIGOLD CONSULTING",
    "",
    "LAUNCH READINESS NOTE",
    "20 NOVEMBER 2026",
    "",
    "THE PORTER PILOT CAN START",
    "ON 23 NOVEMBER ONCE THE",
    "BATTERY INSPECTION IS",
    "SIGNED OFF. PACK 27 STAYS",
    "QUARANTINED.",
    "",
    "SAM WHITFIELD",
)

# ---------------------------------------------------------------------------
# The corpus manifest
# ---------------------------------------------------------------------------

CORPUS: Tuple[CorpusFile, ...] = (
    CorpusFile(
        name="thread-launch-schedule.pdf",
        kind="thread",
        description=(
            "A four-email thread in one PDF about the Porter launch schedule; "
            "each later email quotes the earlier one."
        ),
        emails=THREAD_EMAILS,
    ),
    _single(
        "email-01-fieldstone-redlines.pdf",
        "Single email: counsel sends redlines on the supplier agreement.",
        _email_redlines,
    ),
    _single(
        "email-02-re-redlines.pdf",
        "Single reply email quoting the redlines message.",
        _email_redlines_reply,
    ),
    _single(
        "email-03-launch-review-draft.pdf",
        "Single email: the outside reviewer sends a draft.",
        _email_launch_review_draft,
    ),
    _single(
        "email-04-launch-budget-overage.pdf",
        "Single email: finance flags a battery budget overage.",
        _email_budget_overage,
    ),
    _single(
        "email-05-battery-shipment-confirmation.pdf",
        "Single email: the supplier confirms the battery shipment.",
        _email_shipment,
    ),
    _single(
        "email-06-re-battery-shipment.pdf",
        "Single reply email quoting the shipment confirmation.",
        _email_shipment_reply,
    ),
    _single(
        "email-07-battery-inspection-plan.pdf",
        "Single email: the inspection plan for the battery packs.",
        _email_inspection_plan,
    ),
    _single(
        "email-08-pilot-new-date.pdf",
        "Single email: the pilot date is announced.",
        _email_new_date,
    ),
    _single(
        "email-09-retainer-invoice.pdf",
        "Single email: counsel sends the November invoice.",
        _email_invoice,
    ),
    _single(
        "email-10-re-retainer-invoice.pdf",
        "Single reply email quoting the invoice message.",
        _email_invoice_reply,
    ),
    _single(
        "email-11-launch-review-final-notes.pdf",
        "Single email: the outside reviewer sends final notes.",
        _email_final_notes,
    ),
    _single(
        "email-12-battery-test-results.pdf",
        "Single email: the battery test results are reported.",
        _email_test_results,
    ),
    CorpusFile(
        name=DUPLICATE_PDF_A,
        kind="single",
        description=(
            "First copy of the genuine duplicate: identical to "
            f"{DUPLICATE_PDF_B}."
        ),
        emails=(_email_status_call,),
    ),
    CorpusFile(
        name=DUPLICATE_PDF_B,
        kind="single",
        description=(
            "Second copy of the genuine duplicate: identical to "
            f"{DUPLICATE_PDF_A}."
        ),
        emails=(_email_status_call,),
    ),
    CorpusFile(
        name=ALTERED_PDF_A,
        kind="single",
        description=(
            "First copy of the altered quote: the quoted shipment text is "
            "accurate."
        ),
        emails=(_email_forward_a,),
    ),
    CorpusFile(
        name=ALTERED_PDF_B,
        kind="single",
        description=(
            "Second copy of the altered quote: the same forward with changed "
            "wording inside the quoted text."
        ),
        emails=(_email_forward_b,),
    ),
    CorpusFile(
        name=SCAN_PDF,
        kind="scan",
        description=(
            "A scanned readiness note rendered as an image-only page with no "
            "text layer; only OCR can recover its words."
        ),
    ),
)


def iter_emails() -> Iterable[Email]:
    for corpus_file in CORPUS:
        yield from corpus_file.emails


# ---------------------------------------------------------------------------
# Safety validation
# ---------------------------------------------------------------------------

_EMAIL_ADDRESS_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+")


def all_email_addresses() -> List[str]:
    addresses: List[str] = []
    for email in iter_emails():
        for header_text in (
            email.from_address,
            ", ".join(email.to),
            ", ".join(email.cc),
            " ".join(email.quoted),
        ):
            addresses.extend(_EMAIL_ADDRESS_RE.findall(header_text))
    return addresses


def validate_corpus() -> None:
    """Fail loudly if the invented corpus breaks the safety rules."""
    for person in PEOPLE:
        for address in person.all_emails:
            domain = address.rsplit("@", 1)[1].lower()
            if domain not in RESERVED_DOMAINS:
                raise ValueError(
                    f"email address {address!r} uses a non-reserved domain"
                )
        if person.phone and "555" not in person.phone:
            raise ValueError(
                f"phone number {person.phone!r} is not in the fictional 555 range"
            )

    for address in all_email_addresses():
        domain = address.rsplit("@", 1)[1].lower()
        if domain not in RESERVED_DOMAINS:
            raise ValueError(
                f"email address {address!r} uses a non-reserved domain"
            )

    parts = [_render_readme_text()]
    for email in iter_emails():
        parts.append(email.from_address)
        parts.extend(email.to)
        parts.extend(email.cc)
        parts.append(email.subject)
        parts.append(email.date)
        parts.extend(email.body)
        parts.extend(email.quoted)
    for person in PEOPLE:
        parts.extend(person.all_emails)
        if person.phone:
            parts.append(person.phone)
    parts.extend(SCAN_LINES)
    parts.append(_render_answer_key_md())
    parts.append(json.dumps(build_answer_key(), sort_keys=True, ensure_ascii=False))
    lowered = "\n".join(parts).lower()
    for forbidden in FORBIDDEN_STRINGS:
        if forbidden in lowered:
            raise ValueError(f"forbidden string {forbidden!r} appears in corpus")


# ---------------------------------------------------------------------------
# PDF writing (standard library only, uncompressed PDF 1.4)
# ---------------------------------------------------------------------------


def _escape_pdf_string(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )


def _wrap(text: str, width: int) -> List[str]:
    if text == "":
        return [""]
    words = text.split()
    lines: List[str] = []
    current = ""
    for word in words:
        candidate = word if not current else current + " " + word
        if len(candidate) <= width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _quoted_page_lines(quoted: Sequence[str]) -> List[str]:
    """Wrap quoted text before restoring the marker on every physical line."""
    physical: List[str] = []
    for line in quoted:
        bare = line[2:] if line.startswith("> ") else line
        if bare in ("", ">"):
            physical.append(">")
            continue
        physical.extend("> " + part for part in _wrap(bare, 70))
    return physical


def _email_page_lines(email: Email) -> List[Tuple[int, str]]:
    lines: List[Tuple[int, str]] = [
        (10, "From: " + email.from_address),
        (10, "To: " + ", ".join(email.to)),
    ]
    if email.cc:
        lines.append((10, "Cc: " + ", ".join(email.cc)))
    lines.append((10, "Subject: " + email.subject))
    lines.append((10, "Date: " + email.date))
    lines.append((10, ""))
    for line in email.body:
        lines.append((12, line))
    if email.quoted:
        lines.append((12, ""))
        for line in _quoted_page_lines(email.quoted):
            lines.append((12, line))
    return lines


def _page_stream(lines: Sequence[Tuple[int, str]]) -> bytes:
    out: List[str] = []
    y = 740
    for size, text in lines:
        for sub in _wrap(text, 80 if size <= 10 else 72):
            escaped = _escape_pdf_string(sub)
            out.append(f"BT /F1 {size} Tf 50 {y} Td ({escaped}) Tj ET")
            y -= size + 4
    return ("\n".join(out) + "\n").encode("ascii")


def _assemble_pdf(objects: dict) -> bytes:
    highest = max(objects)
    out = bytearray(b"%PDF-1.4\n")
    offsets: dict = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode("ascii")
        out += objects[number]
        out += b"\nendobj\n"
    xref_position = len(out)
    out += f"xref\n0 {highest + 1}\n".encode("ascii")
    out += b"0000000000 65535 f \n"
    for number in range(1, highest + 1):
        out += f"{offsets[number]:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {highest + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_position}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)


def _text_pdf(page_streams: Sequence[bytes]) -> bytes:
    count = len(page_streams)
    kids = " ".join(f"{5 + 2 * i} 0 R" for i in range(count))
    objects: dict = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode("ascii"),
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for index, stream in enumerate(page_streams):
        content_number = 4 + 2 * index
        page_number = 5 + 2 * index
        objects[content_number] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream"
        )
        objects[page_number] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {content_number} 0 R >>"
        ).encode("ascii")
    return _assemble_pdf(objects)


def _scan_pdf(image_data: bytes, width: int, height: int) -> bytes:
    content_stream = b"q\n0 g\n612 0 0 792 0 0 cm\n/Im1 Do\nQ\n"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        3: (
            f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} "
            f"/ImageMask true /BitsPerComponent 1 /Decode [1 0] "
            f"/Length {len(image_data)} >>\nstream\n"
        ).encode("ascii")
        + image_data
        + b"\nendstream",
        4: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /XObject << /Im1 3 0 R >> >> /Contents 5 0 R >>"
        ),
        5: (
            f"<< /Length {len(content_stream)} >>\nstream\n".encode("ascii")
            + content_stream
            + b"\nendstream"
        ),
    }
    return _assemble_pdf(objects)


# ---------------------------------------------------------------------------
# A tiny 5x7 bitmap font for the scanned page (standard library only)
# ---------------------------------------------------------------------------


def _glyph(rows: Sequence[str]) -> Tuple[int, ...]:
    return tuple(
        sum((1 << (4 - column)) for column, char in enumerate(row) if char == "#")
        for row in rows
    )


_FONT = {
    "A": _glyph([".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"]),
    "B": _glyph(["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."]),
    "C": _glyph([".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."]),
    "D": _glyph(["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."]),
    "E": _glyph(["#####", "#....", "#....", "####.", "#....", "#....", "#####"]),
    "F": _glyph(["#####", "#....", "#....", "####.", "#....", "#....", "#...."]),
    "G": _glyph([".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."]),
    "H": _glyph(["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"]),
    "I": _glyph(["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"]),
    "J": _glyph(["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."]),
    "K": _glyph(["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"]),
    "L": _glyph(["#....", "#....", "#....", "#....", "#....", "#....", "#####"]),
    "M": _glyph(["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"]),
    "N": _glyph(["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"]),
    "O": _glyph([".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."]),
    "P": _glyph(["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."]),
    "Q": _glyph([".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"]),
    "R": _glyph(["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"]),
    "S": _glyph([".####", "#....", "#....", ".###.", "....#", "....#", "####."]),
    "T": _glyph(["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."]),
    "U": _glyph(["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."]),
    "V": _glyph(["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."]),
    "W": _glyph(["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"]),
    "X": _glyph(["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"]),
    "Y": _glyph(["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."]),
    "Z": _glyph(["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"]),
    "0": _glyph([".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."]),
    "1": _glyph(["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."]),
    "2": _glyph([".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"]),
    "3": _glyph(["#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."]),
    "4": _glyph(["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."]),
    "5": _glyph(["#####", "#....", "####.", "....#", "....#", "#...#", ".###."]),
    "6": _glyph([".###.", "#....", "#....", "####.", "#...#", "#...#", ".###."]),
    "7": _glyph(["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."]),
    "8": _glyph([".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."]),
    "9": _glyph([".###.", "#...#", "#...#", ".####", "....#", "....#", ".###."]),
    ".": _glyph([".....", ".....", ".....", ".....", ".....", ".##..", ".##.."]),
    " ": _glyph([".....", ".....", ".....", ".....", ".....", ".....", "....."]),
}


def _scanned_bitmap(text_lines, width=612, height=792, scale=3, left=40, top=60):
    """Render ``text_lines`` into packed 1-bit-per-pixel image data."""
    for line in text_lines:
        for char in line:
            if char not in _FONT:
                raise ValueError(f"scanned page has no glyph for {char!r}")

    painted = set()
    y = top
    for line in text_lines:
        x = left
        for char in line:
            glyph = _FONT[char]
            for row in range(7):
                bits = glyph[row]
                for column in range(5):
                    if bits & (1 << (4 - column)):
                        for dy in range(scale):
                            for dx in range(scale):
                                painted.add(
                                    (x + column * scale + dx, y + row * scale + dy)
                                )
            x += 6 * scale
        y += 8 * scale

    row_bytes = (width + 7) // 8
    data = bytearray(row_bytes * height)
    for px, py in painted:
        if 0 <= px < width and 0 <= py < height:
            data[py * row_bytes + (px // 8)] |= 1 << (7 - (px % 8))
    return bytes(data)


# ---------------------------------------------------------------------------
# README generation
# ---------------------------------------------------------------------------


def thread_join(person: Person) -> Tuple[int, Email, str]:
    """Return ``(index, email, role)`` for the first thread message where
    ``person`` is a To or Cc recipient."""
    for index, email in enumerate(THREAD_EMAILS):
        header = person.primary_header
        if header in email.cc:
            return index, email, "Cc"
        if header in email.to:
            return index, email, "To"
    raise ValueError(f"{person.name} is not a recipient of the thread")


def _render_readme_text() -> str:
    two = TWO_ADDRESS_PERSON
    late_index, _, late_role = thread_join(LATE_RECIPIENT)
    ordinal = ("first", "second", "third", "fourth", "fifth")[late_index]
    lines = [
        "# data/sample",
        "",
        "Invented sample documents for WhatWasThatNow. Everything in this",
        "directory is fictional: the people, organizations, product names, dates",
        "and events are invented, and no real name, address, phone number,",
        "account number or case detail appears here. Email addresses use the",
        "reserved example domains example.com, example.org and example.net, and",
        "the phone number below uses the fictional 555 range.",
        "",
        "Regenerate the corpus with:",
        "",
        "    python3 scripts/generate_sample.py",
        "",
        "The generator uses only the Python standard library and is fully",
        "deterministic: running it twice on a clean tree produces byte-identical",
        "files.",
        "",
        "The answer key for this corpus is `answer-key.json` (machine-readable)",
        "and `answer-key.md` (human-readable). Both are generated by the same",
        "script from the same source of truth, and record the expected emails,",
        "dates, participants and ten test searches. Like the corpus, the answer",
        "key is invented.",
        "",
        "## People",
        "",
        f"- {two.name} uses two email addresses, {two.primary_email} and "
        f"{two.other_emails[0]}, and the phone number {two.phone}. The two "
        f"addresses appear in different emails, never in the same header.",
        f"- {LATE_RECIPIENT.name} ({LATE_RECIPIENT.primary_email}) is the "
        f"recipient added late to the four-email thread: they are not a To or "
        f"Cc recipient of the first message, and join as a {late_role} on the "
        f"{ordinal} message of thread-launch-schedule.pdf.",
        "",
        "## Files",
        "",
    ]
    for corpus_file in CORPUS:
        lines.append(f"- `{corpus_file.name}` - {corpus_file.description}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Answer key generation
# ---------------------------------------------------------------------------

ANSWER_KEY_JSON = "answer-key.json"
ANSWER_KEY_MD = "answer-key.md"


def _parse_header(header: str) -> Tuple[str, str]:
    """Split a ``Name <address>`` header into its name and address parts."""
    name, separator, address = header.rpartition(" <")
    if not separator:
        return header, header
    if address.endswith(">"):
        address = address[:-1]
    return name, address


def _email_occurrences() -> List[Tuple[CorpusFile, Email, int, str]]:
    """Return every email occurrence as ``(file, email, position, id)``."""
    occurrences: List[Tuple[CorpusFile, Email, int, str]] = []
    for corpus_file in CORPUS:
        for position, email in enumerate(corpus_file.emails, start=1):
            occurrences.append(
                (corpus_file, email, position, f"{corpus_file.name}#{position}")
            )
    return occurrences


def _file_demonstrations(corpus_file: CorpusFile) -> Tuple[str, ...]:
    """Return the P1 demonstration(s) a corpus file carries."""
    if corpus_file.kind == "scan":
        return ("scanned-page",)
    if corpus_file.kind == "thread":
        return ("thread-member", "late-added-recipient")
    if corpus_file.name in (DUPLICATE_PDF_A, DUPLICATE_PDF_B):
        return ("duplicate-copy",)
    if corpus_file.name in (ALTERED_PDF_A, ALTERED_PDF_B):
        return ("altered-copy",)
    return ()


def _header_recipients(headers: Sequence[str]) -> List[dict]:
    return [
        {"name": name, "address": address}
        for name, address in (_parse_header(header) for header in headers)
    ]


def _time_zone(date: str) -> str:
    match = re.search(r"([+-]\d{4})$", date)
    return match.group(1) if match else "unknown"


def _quoted_source_id(email: Email, occurrences) -> str | None:
    """Return the id of the email this one quotes, or None."""
    if not email.quoted:
        return None
    match = re.match(r"^> On (.+), (.+) wrote:$", email.quoted[0])
    if match is None:
        return None
    date, name = match.group(1), match.group(2)
    for _, source, _, source_id in occurrences:
        if source.date == date and _display_name(source.from_address) == name:
            return source_id
    return None


def _thread_file_name() -> str:
    for corpus_file in CORPUS:
        if corpus_file.kind == "thread":
            return corpus_file.name
    raise ValueError("no thread file in corpus")


def _identifier_appearances(identifier: str, occurrences) -> List[str]:
    """Return ids of emails whose headers or body mention ``identifier``."""
    ids: List[str] = []
    for _, email, _, email_id in occurrences:
        fields = (email.from_address, *email.to, *email.cc, *email.body)
        if any(identifier in field for field in fields):
            ids.append(email_id)
    return ids


def _two_address_fact(occurrences) -> dict:
    person = TWO_ADDRESS_PERSON
    identifiers = [
        {"type": "email", "value": address} for address in person.all_emails
    ]
    if person.phone:
        identifiers.append({"type": "phone", "value": person.phone})
    return {
        "name": person.name,
        "identifiers": identifiers,
        "appearances": {
            entry["value"]: _identifier_appearances(entry["value"], occurrences)
            for entry in identifiers
        },
    }


def _late_recipient_fact() -> dict:
    person = LATE_RECIPIENT
    index, _, role = thread_join(person)
    first_id = f"{_thread_file_name()}#{index + 1}"
    return {
        "name": person.name,
        "email": person.primary_email,
        "role": role,
        "first_appearance": first_id,
        "absent_from": [
            f"{_thread_file_name()}#{position + 1}" for position in range(index)
        ],
    }


def _duplicate_fact() -> dict:
    return {
        "file_a": DUPLICATE_PDF_A,
        "file_b": DUPLICATE_PDF_B,
        "authoritative": DUPLICATE_PDF_A,
        "counts_once": True,
        "note": (
            "The two files are byte-identical copies of the same email. The "
            f"message counts once, and {DUPLICATE_PDF_A} is the authoritative copy."
        ),
    }


def _altered_fact() -> dict:
    a_lines = list(_email_forward_a.quoted)
    b_lines = list(_email_forward_b.quoted)
    return {
        "file_a": ALTERED_PDF_A,
        "file_b": ALTERED_PDF_B,
        "accurate_copy": ALTERED_PDF_A,
        "altered_copy": ALTERED_PDF_B,
        "differing_wording": {
            "accurate_lines": [line for line in a_lines if line not in b_lines],
            "altered_lines": [line for line in b_lines if line not in a_lines],
        },
        "summary": (
            "The altered copy changes 'today' to 'on Monday' and 'fifteen "
            "minutes out' to 'an hour out' inside the quoted shipment text; the "
            "author's own words are unchanged."
        ),
    }


def _scan_document_date() -> str:
    for line in SCAN_LINES:
        if re.fullmatch(r"\d{1,2} [A-Z]{3,9} \d{4}", line):
            return line
    return "unknown"


def _scanned_fact() -> dict:
    return {
        "file": SCAN_PDF,
        "content_exists_only_as_image": True,
        "no_text_layer": True,
        "readable_by": "OCR only",
        "document_date": _scan_document_date(),
        "sent_date": "unknown",
        "sender": "unknown",
        "recipients": "unknown",
        "unknown_values": ["sent_date", "sender", "recipients"],
        "lines": list(SCAN_LINES),
        "note": (
            "Not an email: it has a document date but no sent date, sender "
            "address or recipients. Its words exist only as pixels in an image, "
            "so only OCR can recover them."
        ),
    }


SEARCHES: Tuple[dict, ...] = (
    {
        "id": 1,
        "query": "battery pack inspection",
        "expected_best_result": {
            "file": "email-07-battery-inspection-plan.pdf",
            "page": 1,
            "email_id": "email-07-battery-inspection-plan.pdf#1",
        },
        "reason": (
            "The subject and body are the Monday battery pack inspection plan; "
            "the query terms appear verbatim in the subject."
        ),
        "kind": "keyword-friendly",
    },
    {
        "id": 2,
        "query": "pack 27 charge cycle",
        "expected_best_result": {
            "file": "email-12-battery-test-results.pdf",
            "page": 1,
            "email_id": "email-12-battery-test-results.pdf#1",
        },
        "reason": "Reports that pack 27 failed the charge cycle and is quarantined.",
        "kind": "keyword-friendly",
    },
    {
        "id": 3,
        "query": "battery overage",
        "expected_best_result": {
            "file": "email-04-launch-budget-overage.pdf",
            "page": 1,
            "email_id": "email-04-launch-budget-overage.pdf#1",
        },
        "reason": (
            "Finance flags the battery line over budget because of the "
            "expedited truck."
        ),
        "kind": "keyword-friendly",
    },
    {
        "id": 4,
        "query": "late-delivery remedy",
        "expected_best_result": {
            "file": "email-01-fieldstone-redlines.pdf",
            "page": 1,
            "email_id": "email-01-fieldstone-redlines.pdf#1",
        },
        "reason": "Counsel flags the weak late-delivery remedy in clause 7.",
        "kind": "keyword-friendly",
    },
    {
        "id": 5,
        "query": "November retainer invoice",
        "expected_best_result": {
            "file": "email-09-retainer-invoice.pdf",
            "page": 1,
            "email_id": "email-09-retainer-invoice.pdf#1",
        },
        "reason": "Counsel sends the November retainer invoice and its total.",
        "kind": "keyword-friendly",
    },
    {
        "id": 6,
        "query": "forty battery packs",
        "expected_best_result": {
            "file": "email-05-battery-shipment-confirmation.pdf",
            "page": 1,
            "email_id": "email-05-battery-shipment-confirmation.pdf#1",
        },
        "reason": (
            "The supplier confirms the truck with the forty battery packs "
            "arrives today."
        ),
        "kind": "keyword-friendly",
    },
    {
        "id": 7,
        "query": "clause 12 inspection rights",
        "expected_best_result": {
            "file": "email-02-re-redlines.pdf",
            "page": 1,
            "email_id": "email-02-re-redlines.pdf#1",
        },
        "reason": "Priya asks counsel to check clause 12 on inspection rights.",
        "kind": "keyword-friendly",
    },
    {
        "id": 8,
        "query": "packs passed the bench check",
        "expected_best_result": {
            "file": "email-12-battery-test-results.pdf",
            "page": 1,
            "email_id": "email-12-battery-test-results.pdf#1",
        },
        "reason": (
            "Reports that thirty-nine of forty packs passed the bench check; "
            "the query terms appear in the body."
        ),
        "kind": "keyword-friendly",
    },
    {
        "id": 9,
        "query": "When will the real test begin?",
        "expected_best_result": {
            "file": "email-08-pilot-new-date.pdf",
            "page": 1,
            "email_id": "email-08-pilot-new-date.pdf#1",
        },
        "reason": (
            "The pilot (the real test) is set for Monday 23 November in the "
            "new-date email. This is the only deliberately meaning-only search."
        ),
        "kind": "meaning-only",
    },
    {
        "id": 10,
        "query": "What was the weather forecast for launch day?",
        "expected_best_result": None,
        "reason": (
            "Nothing in the corpus mentions weather or a forecast; the honest "
            "answer is that nothing was found."
        ),
        "kind": "no-match",
    },
)


def _email_demonstrations(corpus_file: CorpusFile, position: int) -> Tuple[str, ...]:
    """Return the demonstrations this message, not just its file, carries."""
    demonstrations = list(_file_demonstrations(corpus_file))
    if corpus_file.kind == "thread":
        late_index, _, _ = thread_join(LATE_RECIPIENT)
        if position != late_index + 1:
            demonstrations.remove("late-added-recipient")
    return tuple(demonstrations)


def _email_record(corpus_file, email, position, email_id, occurrences) -> dict:
    author_name, author_address = _parse_header(email.from_address)
    return {
        "id": email_id,
        "file": corpus_file.name,
        "position": position,
        "page": position,
        "demonstrations": list(_email_demonstrations(corpus_file, position)),
        "subject": email.subject,
        "author": {"name": author_name, "address": author_address},
        "to": _header_recipients(email.to),
        "cc": _header_recipients(email.cc),
        "bcc": "unknown",
        "sent_date": email.date,
        "sent_date_precision": "second",
        "time_zone": _time_zone(email.date),
        "unknown_values": ["bcc"],
        "quotes_email_id": _quoted_source_id(email, occurrences),
        "quoted_text_location": (
            "below the author's own text on the same page" if email.quoted else None
        ),
    }


def build_answer_key() -> dict:
    occurrences = _email_occurrences()
    return {
        "meta": {
            "title": "WhatWasThatNow sample answer key",
            "corpus": "data/sample",
            "generated_by": "scripts/generate_sample.py",
            "note": (
                "The answer key and the corpus are invented. It records every "
                "email occurrence, participant facts and the ten test searches "
                "later phases are graded on. Missing values are stated as "
                "unknown rather than guessed."
            ),
        },
        "files": [
            {
                "name": corpus_file.name,
                "kind": corpus_file.kind,
                "demonstrations": list(_file_demonstrations(corpus_file)),
                "description": corpus_file.description,
            }
            for corpus_file in CORPUS
        ],
        "emails": [
            _email_record(corpus_file, email, position, email_id, occurrences)
            for corpus_file, email, position, email_id in occurrences
        ],
        "participants": {
            "two_address_person": _two_address_fact(occurrences),
            "late_added_recipient": _late_recipient_fact(),
            "duplicate_pair": _duplicate_fact(),
            "altered_pair": _altered_fact(),
            "scanned_page": _scanned_fact(),
        },
        "searches": list(SEARCHES),
    }


def _render_answer_key_md() -> str:
    key = build_answer_key()
    lines = [
        "# Answer key",
        "",
        "Human-readable companion to `answer-key.json`. Both files are generated",
        "by `scripts/generate_sample.py` from the same source of truth as the",
        "corpus, so the key cannot drift from the emails. The key, like the",
        "corpus, is invented.",
        "",
        "## Files",
        "",
        "| file | kind | demonstrations | description |",
        "|------|------|----------------|-------------|",
    ]
    for corpus_file in key["files"]:
        demonstrations = ", ".join(corpus_file["demonstrations"]) or "-"
        lines.append(
            f"| `{corpus_file['name']}` | {corpus_file['kind']} | "
            f"{demonstrations} | {corpus_file['description']} |"
        )
    lines += [
        "",
        "## Emails",
        "",
        "| id | file | page | subject | author | to | cc | sent date | quotes | unknown |",
        "|----|------|------|---------|--------|----|----|-----------|--------|---------|",
    ]
    for email in key["emails"]:
        to = ", ".join(recipient["address"] for recipient in email["to"])
        cc = ", ".join(recipient["address"] for recipient in email["cc"]) or "-"
        unknown = ", ".join(email["unknown_values"]) or "-"
        lines.append(
            f"| {email['id']} | {email['file']} | {email['page']} | "
            f"{email['subject']} | {email['author']['address']} | {to} | {cc} | "
            f"{email['sent_date']} | {email['quotes_email_id'] or '-'} | {unknown} |"
        )

    lines += ["", "## Participants", ""]
    two = key["participants"]["two_address_person"]
    lines.append("### Two-address person")
    lines.append("")
    lines.append(f"- {two['name']} holds:")
    for identifier in two["identifiers"]:
        lines.append(f"  - {identifier['type']}: {identifier['value']}")
    for value, ids in two["appearances"].items():
        lines.append(f"  - {value} appears in: {', '.join(ids)}")

    lines += ["", "### Late-added recipient", ""]
    late = key["participants"]["late_added_recipient"]
    lines.append(
        f"- {late['name']} ({late['email']}) first appears as {late['role']} "
        f"on {late['first_appearance']}; absent from: "
        f"{', '.join(late['absent_from'])}."
    )

    lines += ["", "### Duplicate pair", ""]
    duplicate = key["participants"]["duplicate_pair"]
    lines.append(
        f"- `{duplicate['file_a']}` and `{duplicate['file_b']}` are byte-identical. "
        f"`{duplicate['authoritative']}` is authoritative; the message counts once."
    )

    lines += ["", "### Altered pair", ""]
    altered = key["participants"]["altered_pair"]
    lines.append(
        f"- `{altered['accurate_copy']}` carries the accurate quote; "
        f"`{altered['altered_copy']}` is altered."
    )
    lines.append(f"- {altered['summary']}")
    lines.append(
        f"  - Accurate: {', '.join(altered['differing_wording']['accurate_lines'])}"
    )
    lines.append(
        f"  - Altered: {', '.join(altered['differing_wording']['altered_lines'])}"
    )

    lines += ["", "### Scanned page", ""]
    scanned = key["participants"]["scanned_page"]
    lines.append(
        f"- `{scanned['file']}` exists only as an image (no text layer) and can "
        f"only be read by OCR. {scanned['note']}"
    )
    lines.append(
        f"- Unknown values: {', '.join(scanned['unknown_values'])}."
    )

    lines += ["", "## Ten test searches", ""]
    for search in key["searches"]:
        lines.append(f"### {search['id']}. {search['query']}")
        lines.append("")
        if search["expected_best_result"] is None:
            lines.append("- Expected: nothing found in the corpus.")
        else:
            result = search["expected_best_result"]
            lines.append(
                f"- Expected: `{result['file']}` page {result['page']} "
                f"(`{result['email_id']}`)."
            )
        lines.append(f"- Kind: {search['kind']}.")
        lines.append(f"- Why: {search['reason']}")
        lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


def write_answer_key(target_dir: Path) -> List[str]:
    """Write answer-key.json and answer-key.md under ``target_dir``."""
    target_dir = Path(target_dir)
    (target_dir / ANSWER_KEY_JSON).write_text(
        json.dumps(build_answer_key(), indent=2, ensure_ascii=False, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    (target_dir / ANSWER_KEY_MD).write_text(_render_answer_key_md(), encoding="utf-8")
    return [ANSWER_KEY_JSON, ANSWER_KEY_MD]


# ---------------------------------------------------------------------------
# Generation entry point
# ---------------------------------------------------------------------------


def generate(target_dir: Path) -> List[str]:
    """Write the corpus under ``target_dir`` and return relative file names."""
    validate_corpus()
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    written: List[str] = []
    for corpus_file in CORPUS:
        if corpus_file.kind == "scan":
            data = _scanned_bitmap(SCAN_LINES)
            payload = _scan_pdf(data, 612, 792)
        else:
            payload = _text_pdf(
                [_page_stream(_email_page_lines(email)) for email in corpus_file.emails]
            )
        (target_dir / corpus_file.name).write_bytes(payload)
        written.append(corpus_file.name)

    readme_path = target_dir / "README.md"
    readme_path.write_text(_render_readme_text(), encoding="utf-8")
    written.append("README.md")
    written.extend(write_answer_key(target_dir))
    return written


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate the invented data/sample corpus (deterministic)."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=repo_root() / "data" / "sample",
        help="directory to write (default: data/sample)",
    )
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    generate(args.output_dir)
    for name in sorted(p.name for p in args.output_dir.iterdir()):
        print(name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
