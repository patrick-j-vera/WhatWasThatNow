"""P4-T1: OCR scanned PDF pages and record their confidence.

P3-T2 (``ingest/extract_text.py``) flags image-only PDF pages - pages with no
usable text layer - as ``needs_ocr`` without guessing their words. This module
is the P4 counterpart: it reads one of those pages, runs OCR over it, and
returns the recognized text together with a confidence value.

The pipeline depends on the ``OcrEngine`` protocol, not on any particular
engine, so OCR runs deterministically and offline in tests through an injected
fake. ``OcrmypdfOcrEngine`` is the real engine for the owner's machine: it adds
a text layer with OCRmyPDF (the plan's section 5 decision: "OCRmyPDF 17 or
later and pypdfium2, without Ghostscript"), reads the recognized text from
OCRmyPDF's sidecar, and renders each page with pypdfium2 so Tesseract - the
OCR engine OCRmyPDF drives - can report the word confidences that become the
page's confidence value.

RULE-1 (originals are never modified) holds throughout: the input PDF is read
in memory, OCR runs in a temporary directory, and nothing is written back over
the original file.
"""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

# OCRmyPDF joins the per-page sidecar text with a form feed, so one separator
# unambiguously ends a page without colliding with any line-ending a page's
# text can contain.
_SIDECAR_PAGE_SEPARATOR = "\f"

# Tesseract TSV column indexes. ``conf`` (0..100, or -1 for "no confidence")
# and ``text`` are the last two of the twelve columns.
_TSV_CONF_INDEX = 10
_TSV_TEXT_INDEX = 11
_TSV_WORD_LEVEL = 5


@dataclass(frozen=True)
class OcrResult:
    """OCR output for one scanned PDF page."""

    page_number: int  # 1-based page number within the PDF
    text: str  # the recognized text (empty string when nothing was recognized)
    confidence: float  # mean word confidence, in the range 0.0..1.0


class OcrEngine(Protocol):
    """OCR one or more scanned PDF pages, read-only and in isolation.

    ``pdf_bytes`` is the complete original PDF (never modified); ``page_numbers``
    are the 1-based pages to OCR. The returned tuple holds one ``OcrResult`` per
    requested page, in the requested order.
    """

    def ocr_pages(
        self, pdf_bytes: bytes, page_numbers: Sequence[int]
    ) -> tuple[OcrResult, ...]:
        """Return recognized text and confidence for each requested page."""
        ...


def split_sidecar_text(text: str) -> tuple[str, ...]:
    """Split OCRmyPDF's merged sidecar text into one string per page.

    OCRmyPDF separates pages with a form feed. An empty sidecar is one empty
    page; a trailing separator (a form feed that would only mark a final empty
    page) is dropped.
    """
    parts = text.split(_SIDECAR_PAGE_SEPARATOR)
    if len(parts) > 1 and parts[-1] == "":
        parts = parts[:-1]
    return tuple(parts)


def mean_word_confidence(tsv_text: str) -> float:
    """Return the mean Tesseract word confidence from TSV text, in ``0.0..1.0``.

    Tesseract's TSV output has one row per word with its confidence in column
    10 (0..100) and the recognized text in column 11. Rows that carry no
    confidence (``-1``) or no text are ignored. A page with no confident words
    yields ``0.0``: nothing was recognized, so nothing can be trusted.
    """
    confidences: list[float] = []
    for line in tsv_text.splitlines():
        if not line:
            continue
        columns = line.split("\t")
        if len(columns) <= _TSV_TEXT_INDEX:
            continue
        if columns[0] == "level":  # the header row
            continue
        try:
            level = int(columns[0])
            confidence = float(columns[_TSV_CONF_INDEX])
            text = columns[_TSV_TEXT_INDEX]
        except (ValueError, IndexError):
            continue
        if level != _TSV_WORD_LEVEL:
            continue
        if confidence < 0:
            continue
        if not text.strip():
            continue
        confidences.append(confidence)
    if not confidences:
        return 0.0
    mean = sum(confidences) / len(confidences)
    return min(1.0, max(0.0, mean / 100.0))


class OcrmypdfOcrEngine:
    """Real OCR engine: OCRmyPDF for the text layer, Tesseract for confidence.

    The heavy dependencies are imported lazily so the module - and every test
    that injects a fake engine - imports without OCRmyPDF or Tesseract being
    installed. The engine writes only inside a temporary directory and returns
    the recognized text and confidence; it never modifies the original.
    """

    def __init__(self, language: str = "eng", tesseract_command: str = "tesseract"):
        self.language = language
        self.tesseract_command = tesseract_command

    def ocr_pages(
        self, pdf_bytes: bytes, page_numbers: Sequence[int]
    ) -> tuple[OcrResult, ...]:
        import ocrmypdf  # local import: only the real engine needs OCRmyPDF

        requested = list(page_numbers)
        if not requested:
            return ()

        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(pdf_bytes)
        try:
            total_pages = len(pdf)
        finally:
            pdf.close()

        for page_number in requested:
            if not 1 <= page_number <= total_pages:
                raise ValueError(
                    f"page {page_number} is outside this {total_pages}-page PDF"
                )

        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            input_path = directory / "input.pdf"
            output_path = directory / "output.pdf"
            sidecar_path = directory / "sidecar.txt"
            input_path.write_bytes(pdf_bytes)

            # Limit OCRmyPDF to the requested pages so already-digital pages are
            # not rejected, and force OCR on those pages because P3-T2 also
            # flags scanned pages carrying a short text stamp.
            ocrmypdf.ocr(
                input_path,
                output_path,
                language=[self.language],
                output_type="pdf",  # plain PDF output (section 5)
                sidecar=str(sidecar_path),
                pages=",".join(str(number) for number in sorted(set(requested))),
                force_ocr=True,
                jobs=1,
                progress_bar=False,
            )
            page_texts = sidecar_path.read_text(encoding="utf-8").split(
                _SIDECAR_PAGE_SEPARATOR
            )
            if len(page_texts) == total_pages + 1 and page_texts[-1] == "":
                page_texts = page_texts[:-1]
            if len(page_texts) != total_pages:
                raise RuntimeError(
                    "OCR sidecar text has "
                    f"{len(page_texts)} page(s) for a {total_pages}-page PDF"
                )

            results = []
            for page_number in requested:
                text = page_texts[page_number - 1]
                results.append(
                    OcrResult(
                        page_number=page_number,
                        text=text,
                        confidence=self._page_confidence(
                            pdf_bytes, page_number, directory
                        ),
                    )
                )
            return tuple(results)

    def _page_confidence(
        self, pdf_bytes: bytes, page_number: int, directory: Path
    ) -> float:
        """Return the mean word confidence Tesseract reports for one page.

        The page is rendered to a PNG with pypdfium2 (the plan's rasterizer)
        and Tesseract reads it back as TSV; the confidence is aggregated by
        ``mean_word_confidence``.
        """
        import pypdfium2 as pdfium

        image_path = directory / f"page-{page_number}.png"
        pdf = pdfium.PdfDocument(pdf_bytes)
        try:
            page = pdf[page_number - 1]
            try:
                bitmap = page.render(scale=300 / 72)  # 300 DPI
                bitmap.to_pil().save(image_path)
            finally:
                page.close()
        finally:
            pdf.close()
        return mean_word_confidence(self._tesseract_tsv(image_path))

    def _tesseract_tsv(self, image_path: Path) -> str:
        """Run Tesseract TSV over one rendered page and return its stdout."""
        result = subprocess.run(
            [
                self.tesseract_command,
                str(image_path),
                "stdout",
                "-l",
                self.language,
                "tsv",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout


class FakeOcrEngine:
    """Deterministic in-memory engine for the offline demo and tests.

    Returns an invented placeholder for every requested page so the
    ``--fake-transport`` path can exercise the OCR step without OCRmyPDF or
    Tesseract and without touching a real document. Never used with real data.
    """

    def __init__(self, confidence: float = 0.97):
        self.confidence = confidence

    def ocr_pages(
        self, pdf_bytes: bytes, page_numbers: Sequence[int]
    ) -> tuple[OcrResult, ...]:
        return tuple(
            OcrResult(
                page_number=page_number,
                text=f"[OCR placeholder for page {page_number}]",
                confidence=self.confidence,
            )
            for page_number in page_numbers
        )
