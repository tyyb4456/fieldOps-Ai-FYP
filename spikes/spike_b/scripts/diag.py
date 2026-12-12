import sys; sys.stdout.reconfigure(encoding="utf-8")
import pathlib; root = pathlib.Path(sys.argv[1]); sys.path[:0] = [str(root), str(root / "scripts")]
import yaml
from run_eval import relevant
from spike import ingest
from spike.embeddings import default_embeddings
from spike.service import exact_terms
from spike.splitting import split_pages
qs = {q["id"]: q for q in yaml.safe_load((root / "eval/questions.yaml").read_text(encoding="utf-8"))["questions"]}
# offline: rebuild chunks in memory (embeddings cached), so it does not depend on the live table
from langchain_core.documents import Document
import numpy as np
meta = ingest.corpus_meta(); emb = default_embeddings(); C = []
for d, m in meta.items():
    pages = ingest.load_pages("pymupdf4llm", d)
    if not any(p["text"].strip() for p in pages): continue
    for c in split_pages(pages, 1000, 150, repeat_table_header=True):
        C.append(Document(page_content=f"{ingest.context_line(m, c.metadata['section_path'])}\n{c.page_content}", metadata={**c.metadata, "corpus_id": d}))
M = np.array(emb.embed_documents([c.page_content for c in C]))
for i in sys.argv[2].split(","):
    q = qs[i]; s = M @ np.array(emb.embed_query(q["q"])); o = np.argsort(-s)
    rel = [(int(r) + 1, round(float(s[j]), 3), C[j]) for r, j in enumerate(o) if relevant(C[j], q["answers"])]
    print("=====", i, q["q"], "| terms", exact_terms(q["q"]), "| top sim", round(float(s[o[0]]), 3), "| relevant chunks:", [(r, v) for r, v, _ in rel[:5]])
    for r, v, c in rel[:1]: print("  RELEVANT rank", r, "p", c.metadata["page_start"], repr(c.page_content[:500]))
    for j in o[:2]: print("  TOP p", C[j].metadata["page_start"], C[j].metadata["corpus_id"], repr(C[j].page_content[:300]))
print("answerable with identifiers:", {i: exact_terms(q["q"]) for i, q in qs.items() if exact_terms(q["q"])})
