"""MarkdownHeaderTextSplitter -> RecursiveCharacterTextSplitter (Doc 07 §8), plus the small amount of
post-processing the spike needed: page ranges from page markers, chunk_type, and (optionally) repeating
the table header row in table fragments."""

from __future__ import annotations

import re

from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

HEADERS = [("#", "h1"), ("##", "h2"), ("###", "h3"), ("####", "h4")]
MARKER_RE = re.compile(r"<!-- page (\d+) -->")
SEP_ROW_RE = re.compile(r"^\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*$")
CODE_RE = re.compile(r"\b(?:[A-Z]{1,3}-?\d{1,4}[A-Z]?|\d{2,}-\d{2,}(?:-\d+)*|[A-Z]{2,}\d{2,}[A-Z0-9-]*)\b")


def join_pages(pages: list[dict]) -> str:
    return "\n\n".join(f"<!-- page {p['page']} -->\n{p['text']}" for p in pages)


def chunk_type(text: str) -> str:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if lines and sum(ln.lstrip().startswith("|") for ln in lines) / len(lines) > 0.5:
        return "table"
    if re.search(r"\b(WARNING|CAUTION|DANGER)\b", text):
        return "warning"
    if len(re.findall(r"(?m)^\s*\d{1,2}[.)]\s+\S", text)) >= 2:
        return "procedure"
    return "prose"


def _repeat_table_header(chunks: list[Document]) -> list[Document]:
    """If a chunk starts inside a table (first line is a '|' row and the second line is not a separator),
    prefix the header + separator rows of the table it came from."""
    last_header: tuple[str, str] | None = None
    out = []
    for c in chunks:
        lines = c.page_content.splitlines()
        body = [ln for ln in lines if not MARKER_RE.fullmatch(ln.strip())]
        if (
            last_header
            and body
            and body[0].lstrip().startswith("|")
            and not (len(body) > 1 and SEP_ROW_RE.match(body[1]))
        ):
            c = Document(page_content="\n".join(last_header) + "\n" + c.page_content, metadata=dict(c.metadata))
            c.metadata["table_header_repeated"] = True
        for i in range(len(lines) - 1):
            if lines[i].lstrip().startswith("|") and SEP_ROW_RE.match(lines[i + 1]):
                last_header = (lines[i], lines[i + 1])
        out.append(c)
    return out


def split_pages(
    pages: list[dict], chunk_size: int, overlap: int, repeat_table_header: bool = False
) -> list[Document]:
    text = join_pages(pages)
    sections = MarkdownHeaderTextSplitter(HEADERS, strip_headers=False).split_text(text)
    rec = RecursiveCharacterTextSplitter(chunk_size=chunk_size, chunk_overlap=overlap, add_start_index=True)
    chunks = rec.split_documents(sections)
    if repeat_table_header:
        chunks = _repeat_table_header(chunks)

    out: list[Document] = []
    cur_page = pages[0]["page"] if pages else 1
    for c in chunks:
        markers = [(m.start(), int(m.group(1))) for m in MARKER_RE.finditer(c.page_content)]
        if markers:
            first_pos, first_page = markers[0]
            has_text_before = c.page_content[:first_pos].strip() != ""
            page_start = first_page - 1 if has_text_before and first_page > 1 else first_page
            page_end = markers[-1][1]
        else:
            page_start = page_end = cur_page
        cur_page = page_end
        content = MARKER_RE.sub("", c.page_content).strip()
        content = re.sub(r"\n{3,}", "\n\n", content)
        if len(content) < 20:
            continue
        section_path = " > ".join(c.metadata[k] for _, k in HEADERS if k in c.metadata)
        out.append(
            Document(
                page_content=content,
                metadata={
                    "section_path": section_path[:500],
                    "page_start": page_start,
                    "page_end": page_end,
                    "start_index": c.metadata.get("start_index"),
                    "chunk_type": chunk_type(content),
                    "table_header_repeated": c.metadata.get("table_header_repeated", False),
                },
            )
        )
    for i, d in enumerate(out):
        d.metadata["chunk_index"] = i
    return out


def structure_stats(chunks: list[Document]) -> dict:
    """Probes for broken structure: table fragments with no header, numbered procedures cut mid-way,
    warnings separated from their text."""
    headerless_table_fragments = 0
    split_procedures = 0
    orphan_warnings = 0
    for c in chunks:
        lines = [ln for ln in c.page_content.splitlines() if ln.strip()]
        if lines and lines[0].lstrip().startswith("|") and not (len(lines) > 1 and SEP_ROW_RE.match(lines[1])):
            headerless_table_fragments += 1
        if lines and re.match(r"^\s*([2-9]|1\d)[.)]\s+\S", lines[0]):
            split_procedures += 1
        if lines and re.search(r"\b(WARNING|CAUTION|DANGER)\b", lines[-1]) and len(lines[-1]) < 40:
            orphan_warnings += 1
    sizes = sorted(len(c.page_content) for c in chunks) or [0]
    return {
        "chunks": len(chunks),
        "median_chars": sizes[len(sizes) // 2],
        "max_chars": sizes[-1],
        "headerless_table_fragments": headerless_table_fragments,
        "procedures_starting_mid_list": split_procedures,
        "warning_heading_cut_from_text": orphan_warnings,
    }
