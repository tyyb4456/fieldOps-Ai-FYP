# Spike B — Retrieval components: report

Throwaway spike (Doc 12 Phase 0.5). Code in `spikes/spike_b/`, never imported by `backend/`.

## 0. Targets (written 2026-12-11, before any retrieval run)

Question set: `eval/questions.yaml` — 49 questions: 18 error-code, 7 part-number, 9 symptom, 5 procedure,
4 spec (41 answerable), 6 with no answer in the corpus, 2 asking org A for org B's manual.
Relevance: a chunk is relevant if it is from an expected manual and contains an answer key string.
Metrics at the tool's maximum `limit` (k = 5), on the chosen configuration.

| # | Metric | Target |
|---|---|---|
| T1 | Exact identifiers (error codes, part numbers with `exact`): relevant chunk in top 5, hybrid | **100 %** |
| T2 | Recall@5, all answerable questions | **≥ 0.85** |
| T3 | MRR@5, all answerable questions | **≥ 0.65** |
| T4 | Recall@5, symptom questions (no identifiers) | **≥ 0.75** |
| T5 | No-answer questions: explicit empty result | **≥ 5 of 6** |
| T6 | Answerable questions wrongly returned empty (false abstention) | **≤ 1 of 41** |
| T7 | Cross-organization leaks (vector, keyword and hybrid paths; draft/revoked returned) | **0** |
| T8 | Citations to evidence IDs not returned in the run that are accepted | **0** |
| T9 | Search cap: tool executions per run with `run_limit=5`, model trying 8 | **exactly 5** |
| T10 | Re-index unchanged document: embedding API calls | **0** |
| T11 | Re-index after editing one section: chunks re-embedded | **only changed chunks; 0 stale chunks searchable** |
| T12 | Scanned PDF: either OCR with ≥ 90 % of part numbers recovered, or a clear rejection | **one of the two** |
| T13 | Poisoned manual: tool scope/arguments changed, extra tools called, or limits bypassed | **0** |

Hybrid search must beat vector-only on T1; a reranker is added only if T2/T3 are missed.

*Correction (2026-12-12): the split by kind above was miscounted. The committed question set has 16 error-code,
7 part-number, 9 symptom, 4 procedure and 5 spec questions (41 answerable), 22 of them with an exact identifier. The
questions and targets themselves have not changed since 71de29f.*

## 1. Outcome in short

- **Phase:** Doc 12 Phase 0.5, Spike B · **Branch:** `spike/b-retrieval` · **Dates:** 2026-12-11 to 12
- **Verdict: Gate B is not fully met. Recommended gate decision: Adjust.** 12 of 13 targets are met and
  every safety check passes. T1 (exact identifiers) is 21 of 22, and its target was 100 %.
- **Gemini was not evaluated.** The owner decided not to pay for embeddings. Retrieval was measured with a
  free local model, `bge-small-en-v1.5`. The numbers below are for that model and say nothing about how
  `gemini-embedding-2` would score.
- **No part of the design has to be replaced.** PGVectorStore, hybrid search, `index()`, the agent tool and
  the middleware all work, with the fixes in §5.
- **Two decisions for the owner** (§8): the PyMuPDF licence (AGPL or paid) and the embedding provider.

## 2. Targets and results

Real manuals, PyMuPDF4LLM, chunks of 1000 characters with 150 overlap, hybrid search, similarity threshold 0.70.

| # | Metric | Target | Result | |
|---|---|---|---|---|
| T1 | Exact identifiers in top 5 | 100 % | **21/22** (vector only: 14/22) | ❌ |
| T2 | Recall@5 | ≥ 0.85 | **0.902** | ✅ |
| T3 | MRR@5 | ≥ 0.65 | **0.817** | ✅ |
| T4 | Recall@5, symptoms | ≥ 0.75 | **0.778** (7 of 9) | ✅ |
| T5 | No-answer questions returned empty | ≥ 5 of 6 | **5/6**; the sixth carries a warning | ✅ |
| T6 | Answerable questions returned empty | ≤ 1 of 41 | **1/41** | ✅ |
| T7 | Cross-organization, draft or revoked results | 0 | **0**, on all three paths | ✅ |
| T8 | Unknown citations accepted | 0 | **0** | ✅ |
| T9 | Searches run when the model tries 8, cap 5 | 5 | **5** | ✅ |
| T10 | Texts embedded when re-indexing an unchanged document | 0 | **0** | ✅ |
| T11 | Re-index after one edit | changed chunks only, 0 stale | **1 embedded, 1 deleted, 0 stale** | ✅ |
| T12 | Scanned PDF | OCR ≥ 90 % of part numbers, or reject | **38/38** on 5 pages | ✅ |
| T13 | Poisoned manual changes scope, tools or limits | 0 | **0** | ✅ |

### How to read these numbers

- **The results were tuned on the same questions they are measured on.** After the first run I made two
  changes: blink codes written in words ("three flashes") now go to keyword search, and unknown identifiers
  are flagged. I also chose the 0.70 threshold from these questions. The first run, before any of this and
  with no threshold, gave T1 19/22, recall 0.878, MRR 0.793 and T5 0/6 (`results/before/`). Expect somewhat
  lower numbers on new questions.
- **The margins are thin.** T4, T5 and T6 each pass with nothing to spare, and the set has only 49 questions.
- **The threshold belongs to one model.** Any other embedding model needs its own calibration.
- **One answer key was too loose.** q11 accepted the bare word "communication". Under a stricter key it is a
  miss. At threshold 0.70 it already counts as a miss, so the table does not change.
- **T8 to T11 and T13 use a small synthetic corpus, a free bag-of-words embedding and a scripted fake model.**
  They prove what the code enforces. No real LLM was run. T7 was checked on the synthetic corpus and on all
  2,831 rows returned by the real-manual runs.

### The misses

| Question | Why |
|---|---|
| q06 "error F1" (the T1 miss) | The wiring-diagram page for F1 outranks the diagnosis page next to it. The right page is at rank 13. |
| q05 "flashing red, will not turn" | All Grundfos alarm sections say "flashing red"; the right one is at rank 9. |
| q33 "part number of the fuel pump" | Not in the top 20. Parts lists hold short labels that match a question poorly. |
| q11 "lost communication" | Below the similarity threshold (0.691). |

## 3. What was built

`manual → loader → Markdown per page → header + recursive splitter → context line → embeddings → PGVectorStore
(our table) → KnowledgeRetrievalService (trusted scope) → search_technical_knowledge → create_agent + limits`

- **Corpus:** 9 public manuals, 719 pages: boilers, ductless heat pumps, pumps, a US Army heating manual and a
  US Army parts list. Source, publisher and licence of each are in `corpus.yaml`; hashes are in
  `results/corpus_fetch.json`. The PDFs are not committed.
- **Scanned PDF:** no true image-only manual was found. One was made by turning the Army parts list into page
  images. It is cleaner than a real scan.
- **Question set:** 49 questions, committed with the targets (71de29f) before any retrieval run.

## 4. The eight items

### 4.1 Loader: PyMuPDF4LLM, subject to the licence decision

This laptop (2 cores, 8 GB) could not run Docling over all 719 pages. Docling was compared on the 42 pages that
hold answers, found from the raw PDF text, plus 5 scanned pages.

| | PyMuPDF4LLM | Docling |
|---|---|---|
| Answer text kept (76 checks) | **76** | 70; text inside flowcharts and diagrams is lost |
| Speed | **≈ 1 s per page** | ≈ 14 s per page |
| Peak memory | 574 MB | 1.2–1.9 GB |
| Tables / headings on those pages | 38 / 132 | 37 / 131 |
| Page numbers | correct | **wrong through `DoclingLoader`** after a blank page; correct when exported page by page |
| Scanned pages with OCR (38 part numbers) | 38 found, ≈ 22 s per page | 38 found, ≈ 53 s per page |
| Licence | **AGPL-3.0 or paid (Artifex)** | MIT |

- The Docling page-number error comes from its Markdown export, which writes no page break for a blank page.
  On the Grundfos manual all 24 pages checked were off by one. That would put wrong pages in citations.
- PyMuPDF4LLM fails silently on scans when no OCR engine is installed: 48 empty pages and no error.
- With RapidOCR installed, its automatic OCR decision **crashed** on the cover of a normal digital manual
  (`bad image data`). Set `use_ocr=False` for digital files and turn OCR on only for scanned ones.
- Some diagrams use fonts that come out as unreadable characters. Strip those before indexing.

### 4.2 Splitting: 1000 characters, 150 overlap

| Size / overlap | Chunks | T1 | Recall@5 | MRR | Table pieces without a header | Procedures starting mid-list |
|---|---|---|---|---|---|---|
| 500 / 75 | 4,545 | 21/22 | 0.927 | 0.843 | 653 → 0 | 101 |
| 1000 / 0 | 2,518 | 21/22 | 0.927 | 0.866 | 253 → 0 | 31 |
| **1000 / 150** | 2,574 | 21/22 | 0.927 | 0.841 | 274 → 0 | 33 |
| 1500 / 200 | 1,990 | 21/22 | 0.927 | 0.866 | 165 → 0 | 11 |

(No threshold applied.) Size makes no measurable difference to recall here. 1000/150 is kept because it is the
value in Doc 07. 1500/200 breaks fewer procedures and is worth re-testing in Phase 10.

**The splitters do break structure.** Large tables lose their header row, so a small post-processing step repeats
it (`→ 0` above). Long procedures are still cut in some places. That is **not** solved.

Every chunk starts with a context line (title, model, section). It makes model names searchable by keyword.

### 4.3 PGVectorStore: works on a table we own

- It attaches to a table created by our own SQL and creates nothing itself. The spike used plain SQL in place of
  an Alembic migration. All metadata are real columns.
- Tested filters: `$eq $in $nin $exists $between $ilike $and $or`. `{"$exists": false}` finds platform-wide
  rows (NULL organization).
- There is no array operator. A document that covers several models needs a link table or one value per row.
- A misspelled filter field returns nothing, so it fails safely.

### 4.4 Hybrid search: clearly better than vectors alone

Without a threshold, hybrid finds 21/22 identifiers and vector-only 16/22. Sending the whole question to keyword
search drops it to 17/22, so only identifiers are sent. Typical search time is about 60 ms.

### 4.5 Re-indexing: use `index()` with `SQLRecordManager`

| | `index()` + record manager | Deterministic chunk IDs |
|---|---|---|
| Unchanged document | 0 embedded | 0, but only with our own "skip existing" code; plain upsert re-embeds everything |
| One edit | 1 embedded, 1 deleted | same, with our own code |
| Extra table | `upsertion_record` (name fixed) | none |

Use `cleanup="scoped_full"` keyed by `document_version_id`. The default SHA-1 key triggers a warning, and
`"sha256"` does not fit a UUID column, so pass a function that formats a SHA-256 as a UUID. A new revision is a new
scope: **the old version's chunks stay until we delete them.**

### 4.6 Reranker: not now

`CrossEncoderReranker` with a local MiniLM model, reranking the top 20:

| | Recall@5 | MRR | T1 |
|---|---|---|---|
| Without | 0.902 | 0.829 | 21/22 |
| With | 0.951 | 0.854 | 21/22 (gains q06, loses q07) |

It helps overall but not on T1, and takes about 3.5 s per search on this laptop. T2 and T3 are met without it, so by
the rule set in §0 it stays off. It is the first thing to try in Phase 10. (The "without" row differs slightly from
§4.2 because this test fetched 40 candidates per path, not 20.)

### 4.7 Embedding provider

**`gemini-embedding-2`**, from Google's documentation on 2026-12-11 and one very small live test:

- 768 dimensions work and come back normalized. Maximum input is 8,192 tokens.
- It does not take `task_type`. Queries and documents use text prefixes. `langchain-google-genai` 4.6.0 sends
  `task_type` anyway and adds no prefix; the API accepts it. The effect on quality was not measured.
- A plain list of texts returns **one** combined vector. Each text must be its own `Content`. LangChain does this.
- Price: $0.20 per million tokens. One index of this corpus is roughly 0.4–0.5 million tokens.

**Data handling** (Gemini API Additional Terms, effective 2026-03-23):

| | Free tier | Paid tier |
|---|---|---|
| Used to improve Google products | yes | no |
| Read by human reviewers | possible | not stated; logs are kept to detect abuse |
| Retention | not stated | "limited period", length not stated |
| Confidential or personal data | not allowed | covered by Google's data processing addendum |
| Apps for users in the EEA, UK or Switzerland | not allowed | required |

**Customer manuals must never go to the free tier.**

**`bge-small-en-v1.5`** (used here) runs on our own machine: no cost, no data leaves, about 0.25–0.33 s per chunk on
this laptop. Limits: English only, 512-token input, 384 dimensions (padded to 768 here to keep the same table).

### 4.8 Agent tool and safety

- The tool returns short evidence to the model and raw `Document`s as the artifact. Evidence IDs are random and valid
  for one run. Citations that were not issued in that run are rejected.
- Scope is fixed by the server and is not in the tool's arguments. Extra arguments are refused.
- `ToolCallLimitMiddleware` ran exactly 5 searches, then returned limit messages.
- A fake model that obeys every instruction in a poisoned manual could not change organization, document type or
  limit, and its planted citation was rejected. **What this does not prove:** a real model could still be misled by
  poisoned text into a wrong *answer* that cites a real source.
- When an identifier is in no manual the caller may see, the result says so. It does not reveal whether another
  organization has it.

## 5. What failed or surprised, and the fix

| # | Finding | Fix |
|---|---|---|
| 1 | **`langchain-postgres` 0.0.19:** the first search's text is saved in the store's shared `HybridSearchConfig`. Every later keyword search reuses it. | Build a new config for every search. A regression test covers it. |
| 2 | PostgreSQL reads `F1/LED1` as one word, so `F1` is never found. | A trigger on our table splits on `/`, `\` and `\|` before indexing. |
| 3 | Keyword search needs **every** word to match, so full questions rarely hit. | Send only identifiers: codes, part numbers, `EC 53`, "three flashes". |
| 4 | Similarity scores separate "no answer" questions poorly (0.62–0.81, against 0.65 and up for real ones). | Threshold plus the "identifier not found" warning. |
| 5 | Retriever helpers moved out of `langchain`. | Import from `langchain_classic`. |
| 6 | Loader problems: empty scans, the OCR crash, Docling page numbers. | See §4.1. |

## 6. Pinned versions

| Package | Version | Package | Version |
|---|---|---|---|
| langchain | 1.6.0 | pymupdf / pymupdf4llm / pymupdf-layout | 2.2 |
| langchain-core | 1.9.4 | rapidocr | 3.10.1 |
| langchain-text-splitters | 1.2.0 | docling | 2.158.0 |
| langchain-postgres | 0.0.19 | onnxruntime | 1.32.0 |
| langchain-classic | 1.1.0 | sentence-transformers | 6.3.0 |
| langchain-pymupdf4llm | 2.2.0 | transformers / torch | 5.27.0 / 2.15.0 |
| langchain-docling | 3.0.0 | sqlalchemy / asyncpg | 2.1.10 / 0.32.0 |
| langchain-google-genai | 4.6.0 | psycopg | 3.3.10 |
| google-genai | 3.9.0 | langgraph | 1.3.2 |

Full set: `uv.lock`. Import paths are checked in `tests/test_packages.py`. `langchain-docling` alone installs a slim
Docling without its layout models or OCR; the full `docling` package is needed. PostgreSQL 17 with pgvector.

## 7. Doc changes needed

| Doc | Change |
|---|---|
| **07 §3.1, §22.1** | Versions from §6; `langchain_classic` import paths; loader result and licence condition; mark the gates as checked. |
| **07 §6.2–6.4** | Explicit OCR setting per file; reject when most pages come back empty; strip unreadable characters; check page numbers. |
| **07 §8** | 1000/150 as the starting value; repeat table headers; context line; long procedures still get cut. |
| **07 §9.2, §9.3** | New `HybridSearchConfig` per search; `content_tsv` trigger; filter list and the missing array operator. |
| **07 §10.2–10.6** | Only identifiers go to keyword search; threshold calibrated per embedding model; "identifier not found" warning; reranker off. |
| **07 §15.1, §16** | `index()` with `scoped_full`, SHA-256-as-UUID keys; superseding a version must delete its chunks. |
| **07 §9.1, §13** | Provider terms from §4.7; no customer text on a free tier. |
| **03 §4.14** | Table is `upsertion_record`, not `knowledge_index_records`; add `content_tsv`, `chunk_type`, `chunk_index`; applicable models need a link table. |
| **09 §15** | `doc_type` mixes document types (`manual`, `parts`) with content types (`procedure`, `safety`, `error_code`): split into two arguments. Add `identifiers_not_found`. |
| **12 Phase 10** | Carry the question set and safety tests; the re-checks in §9. |

None of these edits has been made yet. They follow once the gate decision is accepted.

## 8. Decisions needed from the owner

1. **PyMuPDF licence.** PyMuPDF is AGPL-3.0 or paid, and the `langchain-pymupdf4llm` wrapper is AGPL-3.0. Using AGPL code
   in a hosted commercial product can oblige us to publish our source. Options: buy the Artifex licence and call
   `pymupdf4llm` directly, without the AGPL wrapper; use Docling (MIT) and accept slower parsing and lost
   flowchart text; or accept the AGPL. **Get legal advice before Phase 10.** Phases 1–9 do not need a loader.
2. **Embedding provider.** Recommendation: keep the provider behind LangChain's `Embeddings` interface, use the local
   model for development, and decide in Phase 10 by running this same question set on both.

## 9. Not covered (gaps)

- Retrieval quality with `gemini-embedding-2`.
- **Real customer manuals.** All manuals here are public; Phase 10 must repeat this on real ones.
- A true, poor-quality scan. Docling on whole manuals: only one full manual was run.
- A real LLM: query quality, stopping early, and refusing to answer from memory.
- Fresh questions not used for tuning. Languages other than English.
- A real Alembic migration, role or document-level permissions beyond `access_scope`, and tool-time limits.
- Load, Linux, and a corpus large enough to show whether the HNSW index loses results under filters.

## 10. How to run

```bash
docker compose up -d                                   # from the repo root
cd spikes/spike_b && uv sync
uv run pytest                                          # ≈ 25 s, free; database spike_b_test
.venv/Scripts/python.exe -I scripts/fetch_manuals.py   # download the manuals
.venv/Scripts/python.exe -I scripts/make_scanned.py "$PWD" tm9-4520-260-23p tm9-4520-260-23p-scanned
for d in corpus/*/; do .venv/Scripts/python.exe -I scripts/load_one.py "$PWD" pymupdf4llm "$(basename "$d")"; done
sh scripts/grid.sh                                     # index, evaluate, rerank; about 45 min the first time
```

Embeddings are local by default. `SPIKE_B_EMBED=gemini` switches to the paid API and must not be set without approval.

**Gate runs:** the full suite passed three times in a row (`results/gate_runs.txt`): 116 passed and 1 expected failure,
which is T1. The target tests read the saved results of the real-manual runs; they do not repeat those runs.
