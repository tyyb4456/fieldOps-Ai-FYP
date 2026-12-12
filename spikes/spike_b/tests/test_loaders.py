"""Item 1 (slow: needs the downloaded corpus). Page numbers, headings and code tables from the chosen loader,
and detection of a scanned PDF that comes back empty."""
import json

import pytest

from spike.config import CACHE, pdf_path
from spike.loaders import load_pymupdf4llm, md_stats

pytestmark = [pytest.mark.slow, pytest.mark.skipif(not pdf_path("grundfos-alpha").exists(), reason="corpus not downloaded")]


def test_pymupdf4llm_keeps_pages_headings_and_code_tables(tmp_path):
    import pymupdf

    src = pymupdf.open(pdf_path("grundfos-alpha"))
    src.select([0, 1, 20, 21])  # includes a page with no text, which must still count as a page
    src.save(tmp_path / "s.pdf")
    pages = load_pymupdf4llm(str(tmp_path / "s.pdf"))
    assert [p.metadata["page"] for p in pages] == [1, 2, 3, 4]
    alarms = pages[3].page_content
    assert "Code 51 (Blocked motor)" in alarms and "**E1**" in alarms and "|**Cause**|**Remedy**|" in alarms
    assert md_stats(pages)["headings"] > 0


def test_scanned_pdf_without_ocr_is_detectable():
    """Without RapidOCR installed the loader returned 48 empty pages and no error. Intake must check this."""
    f = CACHE / "scanned_no_ocr.json"
    if not f.exists():
        pytest.skip("first-run output not cached")
    pages = json.loads(f.read_text(encoding="utf-8"))
    assert len(pages) == 48 and sum(len(p["text"].strip()) < 30 for p in pages) / len(pages) > 0.5
