"""Tests for P4-T1 OCR (``ingest/ocr.py``).

The OCR engine seam is tested in isolation: the pure sidecar/confidence
helpers are driven with invented fixtures, and the pipeline-facing protocol
and fake engine are exercised without OCRmyPDF or Tesseract, so every test is
deterministic, offline and free of real data.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "ocr", REPO_ROOT / "ingest" / "ocr.py"
)
ocr = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = ocr
_SPEC.loader.exec_module(ocr)


TSV_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num"
    "\tleft\ttop\twidth\theight\tconf\ttext"
)


def _tsv(*word_rows):
    lines = [TSV_HEADER]
    for level, conf, text in word_rows:
        lines.append(
            f"{level}\t1\t1\t1\t1\t1\t40\t60\t100\t20\t{conf}\t{text}"
        )
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# split_sidecar_text
# --------------------------------------------------------------------------

def test_split_sidecar_empty_is_one_empty_page():
    assert ocr.split_sidecar_text("") == ("",)


def test_split_sidecar_single_page():
    assert ocr.split_sidecar_text("MARIGOLD CONSULTING\n") == (
        "MARIGOLD CONSULTING\n",
    )


def test_split_sidecar_separates_pages_on_form_feed():
    assert ocr.split_sidecar_text("page one\fpage two") == ("page one", "page two")


def test_split_sidecar_drops_trailing_form_feed():
    assert ocr.split_sidecar_text("page one\f") == ("page one",)


def test_split_sidecar_preserves_empty_inner_pages():
    assert ocr.split_sidecar_text("page one\f\fpage three") == (
        "page one",
        "",
        "page three",
    )


# --------------------------------------------------------------------------
# mean_word_confidence
# --------------------------------------------------------------------------

def test_mean_word_confidence_averages_word_rows():
    tsv = _tsv((5, 95, "MARIGOLD"), (5, 85, "CONSULTING"))

    assert ocr.mean_word_confidence(tsv) == pytest.approx(0.9)


def test_mean_word_confidence_header_only_is_zero():
    assert ocr.mean_word_confidence(TSV_HEADER + "\n") == 0.0


def test_mean_word_confidence_ignores_no_confidence_and_non_word_rows():
    tsv = _tsv(
        (1, -1, ""),  # page-level row, not a word
        (5, -1, ""),  # word row with no confidence
        (5, 80, ""),  # word row with no text
        (5, 90, "PORTER"),  # the only counted word
    )

    assert ocr.mean_word_confidence(tsv) == pytest.approx(0.9)


def test_mean_word_confidence_includes_zero_confidence_words():
    tsv = _tsv((5, 100, "SIGNED"), (5, 0, "OFF"))

    assert ocr.mean_word_confidence(tsv) == pytest.approx(0.5)


def test_mean_word_confidence_clamps_to_unit_range():
    tsv = _tsv((5, 100, "A"), (5, 100, "B"))

    assert ocr.mean_word_confidence(tsv) == 1.0


def test_mean_word_confidence_tolerates_short_rows():
    assert ocr.mean_word_confidence("only\tthree\tcolumns\n") == 0.0


# --------------------------------------------------------------------------
# FakeOcrEngine (deterministic, offline)
# --------------------------------------------------------------------------

def test_fake_engine_returns_one_result_per_requested_page():
    engine = ocr.FakeOcrEngine(confidence=0.63)

    results = engine.ocr_pages(b"%PDF-fake", [3, 1])

    assert [result.page_number for result in results] == [3, 1]
    assert all(result.confidence == 0.63 for result in results)
    assert results[0].text == "[OCR placeholder for page 3]"
    assert results[1].text == "[OCR placeholder for page 1]"


def test_fake_engine_returns_nothing_for_no_pages():
    engine = ocr.FakeOcrEngine()

    assert engine.ocr_pages(b"%PDF-fake", []) == ()

# --------------------------------------------------------------------------
# OcrmypdfOcrEngine (stubbed OCRmyPDF and pypdfium2)
# --------------------------------------------------------------------------

def _install_engine_stubs(monkeypatch, sidecar_text, total_pages=3):
    calls = []

    def fake_ocr(input_path, output_path, **kwargs):
        calls.append(kwargs)
        Path(kwargs["sidecar"]).write_text(sidecar_text, encoding="utf-8")

    ocrmypdf_module = ModuleType("ocrmypdf")
    ocrmypdf_module.ocr = fake_ocr
    monkeypatch.setitem(sys.modules, "ocrmypdf", ocrmypdf_module)

    pdfium_module = ModuleType("pypdfium2")

    class PdfDocument:
        def __init__(self, data):
            self.data = data

        def __len__(self):
            return total_pages

        def close(self):
            pass

    pdfium_module.PdfDocument = PdfDocument
    monkeypatch.setitem(sys.modules, "pypdfium2", pdfium_module)
    return calls


def test_real_engine_limits_ocr_to_requested_pages_and_maps_sidecar(monkeypatch):
    calls = _install_engine_stubs(
        monkeypatch, "page one\fpage two\fpage three"
    )
    engine = ocr.OcrmypdfOcrEngine()
    engine._page_confidence = lambda pdf_bytes, page_number, directory: 0.8

    results = engine.ocr_pages(b"%PDF-fake", [3, 1])

    assert [result.page_number for result in results] == [3, 1]
    assert [result.text for result in results] == ["page three", "page one"]
    assert all(result.confidence == 0.8 for result in results)
    assert calls[0]["pages"] == "1,3"
    assert calls[0]["force_ocr"] is True


def test_real_engine_accepts_an_empty_final_sidecar_page(monkeypatch):
    calls = _install_engine_stubs(monkeypatch, "page one\fpage two\f")
    engine = ocr.OcrmypdfOcrEngine()
    engine._page_confidence = lambda pdf_bytes, page_number, directory: 0.5

    results = engine.ocr_pages(b"%PDF-fake", [3])

    assert [result.text for result in results] == [""]
    assert calls[0]["pages"] == "3"


def test_real_engine_rejects_misaligned_sidecar(monkeypatch):
    _install_engine_stubs(monkeypatch, "page one\fpage two", total_pages=3)
    engine = ocr.OcrmypdfOcrEngine()
    engine._page_confidence = lambda pdf_bytes, page_number, directory: 0.5

    with pytest.raises(RuntimeError):
        engine.ocr_pages(b"%PDF-fake", [1])


def test_real_engine_skips_ocrmypdf_when_no_pages_requested(monkeypatch):
    calls = _install_engine_stubs(monkeypatch, "")
    engine = ocr.OcrmypdfOcrEngine()

    assert engine.ocr_pages(b"%PDF-fake", []) == ()
    assert calls == []
