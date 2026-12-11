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

## Results

(Filled in after the runs.)
