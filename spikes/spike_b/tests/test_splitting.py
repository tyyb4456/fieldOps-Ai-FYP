"""Item 2: MarkdownHeaderTextSplitter + RecursiveCharacterTextSplitter, page ranges, structure probes."""

from spike.splitting import SEP_ROW_RE, split_pages, structure_stats

TABLE = "| Code | Meaning |\n|---|---|\n" + "\n".join(f"| E{i} | Fault number {i} description text |" for i in range(40))
PAGES = [
    {"page": 1, "text": "# Alarms\n\n## Codes\n\n" + TABLE},
    {"page": 2, "text": "## Reset\n\n1. Isolate the pump.\n2. Remove the pump head.\n3. Remove the deposits.\n\n"
                        "WARNING: Disconnect power before servicing."},
    {"page": 3, "text": "Continued text without a heading on page three."},
]


def test_heading_path_and_pages():
    chunks = split_pages(PAGES, 400, 0)
    reset = [c for c in chunks if "Isolate the pump" in c.page_content][0]
    assert reset.metadata["section_path"] == "Alarms > Reset"
    assert reset.metadata["page_start"] == 2
    last = chunks[-1]
    assert last.metadata["page_end"] == 3 and "page three" in last.page_content
    assert all("<!-- page" not in c.page_content for c in chunks)


def test_large_table_split_without_repeat_loses_header():
    chunks = split_pages(PAGES, 400, 0, repeat_table_header=False)
    assert structure_stats(chunks)["headerless_table_fragments"] > 0


def test_large_table_split_with_repeated_header():
    chunks = split_pages(PAGES, 400, 0, repeat_table_header=True)
    table_chunks = [c for c in chunks if "| E" in c.page_content]
    assert len(table_chunks) > 1
    for c in table_chunks:
        lines = [ln for ln in c.page_content.splitlines() if ln.startswith("|")]
        assert lines[0].startswith("| Code") and SEP_ROW_RE.match(lines[1])
    assert structure_stats(chunks)["headerless_table_fragments"] == 0


def test_short_procedure_and_warning_stay_together():
    chunks = split_pages(PAGES, 400, 0)
    proc = [c for c in chunks if "Isolate the pump" in c.page_content][0]
    assert "3. Remove the deposits" in proc.page_content and "WARNING" in proc.page_content
    assert proc.metadata["chunk_type"] in ("warning", "procedure")
