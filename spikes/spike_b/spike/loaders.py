"""Loader wrappers. Both return a list of per-page Markdown Documents with metadata {page (1-based), source}.

- PyMuPDF4LLMLoader(mode="page") gives one Document per page natively.
- DoclingLoader(export_type=MARKDOWN) gives ONE Document for the whole file with no page numbers;
  we ask Docling to emit a page-break placeholder and split on it to recover pages.
  (export_type=DOC_CHUNKS keeps page provenance but uses Docling's own chunker instead of our splitters.)
"""

from __future__ import annotations

import re

from langchain_core.documents import Document

PAGE_BREAK = "<!-- page-break -->"


def load_pymupdf4llm(path: str, use_ocr: bool = False) -> list[Document]:
    """OCR is an explicit choice. With RapidOCR installed, the package's automatic OCR decision crashed
    ("bad image data") on the cover page of a normal digital manual; without it, scanned pages come back empty."""
    from langchain_pymupdf4llm import PyMuPDF4LLMLoader

    docs = PyMuPDF4LLMLoader(path, mode="page", use_ocr=use_ocr).load()
    out = []
    for i, d in enumerate(docs):
        page = d.metadata.get("page")
        out.append(Document(page_content=d.page_content, metadata={"page": (page if page is not None else i) + 1}))
    return out


def _docling_converter(ocr: bool):
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    opts = PdfPipelineOptions(do_ocr=ocr, do_table_structure=True)
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})


def load_docling(path: str, ocr: bool = True) -> list[Document]:
    from langchain_docling import DoclingLoader
    from langchain_docling.loader import ExportType

    loader = DoclingLoader(
        path,
        converter=_docling_converter(ocr),
        export_type=ExportType.MARKDOWN,
        md_export_kwargs={"page_break_placeholder": PAGE_BREAK},
    )
    (doc,) = loader.load()
    pages = doc.page_content.split(PAGE_BREAK)
    return [Document(page_content=p.strip(), metadata={"page": i + 1}) for i, p in enumerate(pages)]


def load_docling_by_page(path: str, ocr: bool = False) -> list[Document]:
    """Correct page numbers: call Docling's converter and export page by page. DoclingLoader's MARKDOWN export
    emits no page break for a blank page, so splitting on the placeholder shifts every later page number."""
    doc = _docling_converter(ocr).convert(path).document
    return [Document(page_content=doc.export_to_markdown(page_no=n), metadata={"page": n}) for n in sorted(doc.pages)]


def load_docling_ocr(path: str) -> list[Document]:
    return load_docling_by_page(path, ocr=True)


def load_pymupdf4llm_ocr(path: str) -> list[Document]:
    return load_pymupdf4llm(path, use_ocr=True)


LOADERS = {
    "pymupdf4llm": load_pymupdf4llm,  # digital PDFs
    "pymupdf4llm_ocr": load_pymupdf4llm_ocr,  # scanned PDFs (needs rapidocr)
    "docling_loader": load_docling,  # DoclingLoader as shipped (wrong page numbers after a blank page)
    "docling": load_docling_by_page,  # digital PDFs, OCR off
    "docling_ocr": load_docling_ocr,  # scanned PDFs
}


def md_stats(pages: list[Document]) -> dict:
    text = "\n".join(p.page_content for p in pages)
    lines = text.splitlines()
    table_rows = [ln for ln in lines if ln.lstrip().startswith("|")]
    # a table = a run of consecutive '|' lines containing a separator row
    tables = len(re.findall(r"(?m)^\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*$", text))
    return {
        "pages_out": len(pages),
        "empty_pages": sum(len(p.page_content.strip()) < 30 for p in pages),
        "chars": len(text),
        "headings": sum(1 for ln in lines if re.match(r"^#{1,6} ", ln)),
        "tables": tables,
        "table_rows": len(table_rows),
    }
