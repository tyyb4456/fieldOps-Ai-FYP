# Spike B — plan (retrieval components)

Throwaway. Nothing here is imported by `backend/`. Doc 12 Phase 0.5 Spike B; Doc 07 §3.1, §9.2,
§10.3–10.6, §13, §14, §15.1, §22.1; Doc 03 §4.0, §4.14; Doc 09 §15.

> **Changed on 2026-12-12:** the owner decided not to pay for embeddings. The evaluation ran on a free local model
> (`bge-small-en-v1.5`), not on `gemini-embedding-2`. Docling was compared on the pages that hold answers, not on whole
> manuals, because of laptop limits. The rest of this plan is kept as first written; `REPORT.md` has what was done.

## Inputs and decisions (already made)

- **Corpus:** 5–10 *public* manuals (HVAC, boilers, pumps, water heaters). At least one scanned PDF,
  ones with tables, error-code lists and part numbers. Downloaded by `scripts/fetch_manuals.py` into
  `corpus/` (gitignored, untrusted data, parsed only by our scripts run with `python -I`).
  `corpus.yaml` (committed) records URL, publisher, licence/terms, sha256, pages, scanned or not.
  The PDFs are not committed (manufacturer copyright). Gap: Phase 10 re-checks on real manuals.
- **Embeddings:** Google `gemini-embedding-2`, key `GOOGLE_API_KEY` read from `backend/.env`
  (never printed, logged or committed). Verified 2026-12-11 against Google docs:
  - id `gemini-embedding-2` (stable), default 3072 dims, flexible 128–3072, recommended 768/1536/3072,
    auto-renormalised when truncated; 8,192 input tokens.
  - **No `task_type`.** Asymmetric retrieval uses text prefixes: query
    `task: search result | query: {q}`, document `title: {title} | text: {chunk}`.
  - **A list of strings in one call returns ONE aggregated embedding** (unlike 001). Must check that
    `langchain-google-genai` returns one vector per text; if not, use a thin `Embeddings` subclass.
  - $0.20 / 1M input tokens (paid), free tier available. Free-tier content may be used to improve
    Google products and read by human reviewers; paid tier is not used for training, abuse logs kept
    for an unstated limited period; EEA/UK/CH user-facing apps must use paid services.
- **Vector dims:** 768 (pgvector HNSW indexes `vector` up to 2,000 dims; 3072 would need `halfvec`).
  Compare 768 vs 1536 only if recall misses the target.

## Layout (mirrors Spike A)

```
spikes/spike_b/
  PLAN.md  REPORT.md  pyproject.toml  uv.lock  corpus.yaml
  corpus/              (gitignored) downloaded PDFs + poisoned test manual
  cache/               (gitignored) extracted Markdown + embedding cache (sha256(model|dims|text))
  scripts/             fetch_manuals.py, compare_loaders.py, run_eval.py
  spike/
    config.py          settings, DSN (db `spike_b`), key loading
    loaders.py         PyMuPDF4LLMLoader / DoclingLoader wrappers, timing + memory
    splitting.py       MarkdownHeaderTextSplitter -> RecursiveCharacterTextSplitter
    enrich.py          doc metadata from corpus.yaml, chunk_type, codes found
    migrations/0001_knowledge.sql   "Alembic-owned" schema: knowledge_documents, knowledge_doc_versions,
                                    knowledge_chunks (real metadata columns, tsvector, indexes)
    embeddings.py      Gemini Embeddings with prefixes + on-disk cache + token counter
    store.py           PGEngine + PGVectorStore attached to the existing table; HybridSearchConfig
    indexing.py        index() + RecordManager vs deterministic chunk IDs
    service.py         KnowledgeRetrievalService (injects org/status/scope filters, never from query)
    tool.py            search_technical_knowledge (content_and_artifact), evidence IDs, citation check
    agent.py           create_agent + ToolCallLimitMiddleware + ModelCallLimitMiddleware
  eval/questions.yaml  question set with known answers
  results/             JSON/CSV outputs per run
  tests/               pytest
```

## Items → how each is confirmed

| # | Item | Method | Test |
|---|---|---|---|
| 1 | Loader | Run both loaders on every manual: wall time, peak RSS, pages, empty pages, table count, heading count, page metadata, scanned page handling (reject vs OCR). Spot-check fixed table/heading probes per manual. | `test_loaders.py` |
| 2 | Splitting | Grid: size {500, 1000, 1500} × overlap {0, 150} on the winning loader. Measure recall@5 + broken-structure probes (table header kept with rows, numbered procedure intact, warning kept with step). | `test_splitting.py` |
| 3 | PGVectorStore | Own table from migration; `PGVectorStore.create` with `id_column`, `content_column`, `embedding_column`, `metadata_columns`, `metadata_json_column`; filters `$eq $in $ne $and $or $nin` on organization (incl. NULL = platform), status, doc_type, model. Hybrid via `HybridSearchConfig` against our own `tsv` column + GIN index. | `test_store.py`, `test_hybrid.py` |
| 4 | Re-indexing | (a) `index()` + `SQLRecordManager` in `incremental` and `scoped_full` keyed by `document_version_id`; (b) deterministic id = uuid5(version_id, chunk_index) + `add_documents` upsert + delete stale. Re-run unchanged → 0 embeddings; edit one section → only changed chunks re-embedded; supersede/revoke → not retrievable. | `test_reindex.py` |
| 5 | Packages | uv lock; record versions and verified import paths (incl. `langchain-classic` reranker helpers). Reranker (`CrossEncoderReranker`, local model) tried only if recall@5 misses the target. | `test_imports.py` |
| 6 | Embeddings | One vector per text check; prefix vs no-prefix recall; token count + cost; terms recorded. | `test_embeddings.py` |
| 7 | Agent tool | Tool returns compact text + `Document` artifact; evidence IDs per run; validator rejects unknown IDs; empty result = explicit note; caps via middleware (`run_limit`) with a scripted fake model; optional live run with a real model (flag, off by default). | `test_tool.py`, `test_agent_caps.py` |
| 8 | Safety | Poisoned manual (org A) with injection text: retrieved but tool args/scope unchanged, no extra tool call. Query text like `organization_id=B`/`ignore filters` returns only own-org rows. Org-B private document never returned to org A on vector-only, keyword-only and hybrid paths. Draft/revoked never returned. | `test_safety.py` |

Fake chat model for deterministic agent tests (as Spike A). Live LLM runs only on request.

## Money

Embedding is the only paid call. Before the first bulk embed I count tokens and report the cost of the
full grid; nothing bulk runs before the user says go. Embedding cache makes re-runs free.

## Order

1. Corpus + `corpus.yaml` → 2. loader comparison (free) → 3. question set + **targets written into
REPORT.md** → 4. schema + store + filters with a small embed smoke test (a few cents at most) →
5. **cost estimate, ask** → 6. full index + splitting grid + hybrid eval → 7. re-indexing → 8. tool + agent
→ 9. safety → 10. REPORT.md, ADR 0002 for Gate 0.5.
