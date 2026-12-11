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


def load_pymupdf4llm(path: str) -> list[Document]:
    from langchain_pymupdf4llm import PyMuPDF4LLMLoader

    docs = PyMuPDF4LLMLoader(path, mode="page").load()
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


LOADERS = {"pymupdf4llm": load_pymupdf4llm, "docling": load_docling}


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
