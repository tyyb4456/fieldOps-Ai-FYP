# ADR 0014 — Knowledge ingestion and retrieval decisions

- **Status:** Accepted (2026-12-25). Part B added on 2026-12-25
- **Date:** 2026-12-25
- **Deciders:** Project owner
- **Related docs:** Doc 05 §5; Doc 07; Doc 08; Doc 09 §14.1, §15; Doc 11 §21; Doc 12 Phase 10; ADR 0002, ADR 0010
  to ADR 0013

## Context

Until now `search_technical_knowledge` answers "knowledge unavailable". Phase 10 gives the agents manuals that an
admin has approved. Spike B (ADR 0002) left four points open: the licence of the PDF loader, the embedding model,
one error code of 22 that was not in the first five results, and a repetition with new questions.

The phase is built in six parts:

- **A.** Measure and decide: loader, piece size, embedding model, exact codes.
- **B.** The registry of documents, the upload, and the checks of a file.
- **C.** Ingestion, publishing, revoking, and indexing again.
- **D.** The search service, `POST /knowledge/search`, and the Knowledge screen.
- **E.** The tools of the agents, and checked citations.
- **F.** The evaluation, and the check of the exit criteria.

The owner accepted the plan and its recommendations on 2026-12-24, with one change: PyMuPDF and not Docling. Each
decision names the part that builds it.

## Decision

### Accepted recommendations

1. **PyMuPDF reads the PDFs**, called directly and not through a LangChain wrapper. (A) See "The licence".
2. **Text recognition is off.** It crashed in Spike B. A scan without text is refused with a clear message. (A)
3. **A file is read in a process of its own**, with limits for time and memory. (B for the checks, C for the text)
4. **Pieces are cut at headings first and then at a size**, with the two splitters of LangChain. The header of a
   table is repeated in each part of it, and a line with title, models and section is embedded with the text. (A)
5. **The embedding model runs on our own machine** with ONNX Runtime and without PyTorch. No text goes to a
   provider, and there is no price per call. (A)
6. **Agents search in English** and copy codes and models exactly. The language of the user is never a filter. (E)
7. **Exact codes come first** (decision 23). (A, D)
8. **No reranker and no approximate vector index yet.** In Spike B a reranker gained one code and lost another, and
   took 3.5 seconds for a search. (D)
9. **An admin must publish a document**; the same admin may upload and publish. (B, C)
10. **Two audiences:** `technical` (default) and `customer`. Customers get knowledge only from documents marked for
    them. (B, E)
11. **Hidden random markers `[ev-…]`** in an answer are checked against the evidence of the run and shown as
    sources. (E)
12. **PDF only, at most 50 MB.** Technicians may open the original. (B, D)
13. **Virus scan:** Windows Defender on the developer's machine, a fake scanner in CI, ClamAV on a server. (B)
14. **The Admin Agent gets no knowledge tool** in this phase. (E)
15. **A technician's assistant may give full repair steps** from an approved document, with the source and with
    safety first. (E)
16. **Files of revoked documents are kept** until an admin asks for their deletion. (C)
17. **Manuals of manufacturers are only for measuring on the developer's machine**: never in Git, in CI, or at a
    model provider. Manuals of the US government may be used everywhere. (A, F)
18. **No real model calls and no paid embeddings** without the owner.

### The licence

19. PyMuPDF is AGPL-3.0, or paid by a contract with Artifex. The owner accepts the AGPL for this project. What this
    means, as we read the [licence](https://www.gnu.org/licenses/agpl-3.0.html) (this is **not legal advice**):
    - Whoever uses the app over a network must be offered its complete source code under the AGPL.
    - A closed or commercial product needs the paid licence, or another loader.
    - Another loader later does not take back what was already published under the AGPL.
20. **It stays replaceable.** Only `app/infrastructure/knowledge/pdf.py` may import it, and a test checks this. It
    gives pages in Markdown with their numbers, and nothing of PyMuPDF leaves the file.

### Decisions made while building Part A

21. **The targets and the questions were committed before the first run** (`devtools/knowledge`, commit 3e5ae3a):
    the 49 questions of Spike B, 57 new ones, and 15 in Urdu and in Roman Urdu. Settings are tuned on the old
    questions only.
22. **PyMuPDF 2.3 with its layout model.** Its older mode was about twice as fast on three pages, but it tears a flowchart apart, so
    that a code and its explanation are no longer together.
23. **The order of the results is ours** (`app/application/knowledge/ranking.py`), and not the rank fusion of
    `PGVectorStore`. Pieces with an identifier of the question come first, those with most of them before the
    others; then those of the own model; diagrams and tables of contents last, because they name every code and
    explain none; then by similarity. This finds F1, which Spike B missed because the wiring diagram won.
    Neighbouring pieces of a section are one result, of at most three pieces. PostgreSQL still finds the words and
    the vectors. A slash still separates words (Doc 07 §9.3).
24. **The threshold decides only whether there is an answer at all.** It no longer removes single pieces: the right
    one is often a little further away than the first.
25. **Marks, long rows of dots and spaces are removed from tables**, because the model reads only 512 tokens. After
    that, 233 of 2,732 pieces are still longer. Their end is missing in the search by meaning, and not in the search
    for codes.
26. **Pieces of 1500 characters with an overlap of 200**, and **`bge-small-en-v1.5`** with a threshold of 0.70. The
    threshold is the one of Spike B, so it was fixed before the new questions existed.

### Results of Part A

12 public manuals with 1,196 pages, on the developer's machine (2 cores, 8 GB). No paid model, and no text left the
machine. "Top 5" means that the answer is in one of the first five results.

| | Target | bge 1500 | bge 1000 | e5 1500 | e5 1000 |
|---|---|---|---|---|---|
| Exact codes, old questions, top 5 | 100% | **100%** | 95.5% ✘ | 100% | 100% |
| Exact codes, new questions, top 5 | ≥ 95% | **100%** | 100% | 100% | 100% |
| Old questions, top 5 | ≥ 85% | **95.1%** | 92.7% | 97.6% | 97.6% |
| New questions, top 5 | ≥ 80% | **81.6%** | 85.7% | 71.4% ✘ | 75.5% ✘ |
| Old questions, MRR | ≥ 0.65 | **0.86** | 0.85 | 0.84 | 0.84 |
| New questions, MRR | ≥ 0.65 | **0.67** | 0.67 | 0.59 ✘ | 0.64 ✘ |
| Asked in Urdu, searched in English, top 5 | ≥ 80% | **60.0% ✘** | 60.0% ✘ | 80.0% | 80.0% |
| No answer: empty, or with a warning | ≥ 90% | **92.9%** | 92.9% | 78.6% ✘ | 78.6% ✘ |
| Has an answer, and yet empty | ≤ 5% | **4.4%** | 3.3% | 3.3% | 3.3% |
| Results of another organization | 0 | **0** | 0 | 0 | 0 |
| Asked in Urdu, searched as it is (goal) | ≥ 60% | 20.0% | 20.0% | 26.7% | 20.0% |
| Asked in Roman Urdu, searched as it is (goal) | ≥ 60% | 26.7% | 26.7% | 46.7% | 53.3% |

**One target is missed:** 9 of 15 English searches for questions in Urdu, instead of 12. They are short and seldom
name the machine, so the right words are found in other manuals. The owner accepted this on 2026-12-25 until
Part F, which measures it again.

What these numbers do not show:

- The new questions were looked at while the search was improved (decisions 23 and 24, and the choice of the
  threshold). They are no longer unseen, and **Part F needs fresh ones**. Two results are close to their targets:
  one more miss among the new questions gives 79.6%, and one more empty answer 5.6%.
- The threshold is an absolute number of one model. It must be measured again for another model.
- Questions and manuals are ours. Real customers and real manuals may differ.

Tried, and not used:

- **Searching for ordinary words** (PostgreSQL full text, joined by rank fusion): new questions fell from 75.5% to
  69.4% with bge, and old ones from 85.4% to 80.5% with e5 (measured with thresholds of 0.73 and 0.87).
- **Both models together:** 67% to 73% instead of 60% for the searches in English, but 76% instead of 82% for the
  new questions, with twice the work.
- **Adding the next piece of the section:** not one answer more, and a longer text for the agent.

The loader needs 1 to 2 seconds for a page and at most 561 MB of memory. The longest manual (213 pages) took 134
seconds, and one of 168 pages took 303 on the busy machine. A scan is refused within a second. Embedding all 2,718
different pieces took 21 minutes with bge while other work was running. A search takes a few milliseconds, without
the embedding of the question.

### Where the docs and the code did not agree

- ADR 0013 said that nothing else in the agent changes in Phase 10. It does: the rules, the answers and the sources.
- Citations in a chat are not checked today, and the IDs `ev-1`, `ev-2` can be guessed. Decision 11 replaces them.
- Doc 07 §12 gives the Admin Agent knowledge, and Doc 09 §15 has no tool for it. Decision 14.
- Doc 07 filters by language, which would hide English manuals from everybody who writes Urdu. Decision 6.
- `Evidence` has no page and `SearchScope` no audience. Parts D and E add them.
- Doc 07 §20 puts everything into `app/knowledge/`. The code is split into the layers of Doc 02 instead.
- Doc 07 §3.1 forbids our own code for joining results. Decision 23 is an exception, and §10.4 names the reason.

### Decisions made while building Part B

27. **Two states instead of one long list.** A version is `quarantined`, `checked` or `rejected`; Part C adds
    `published`, `superseded` and `revoked`. Its check is a job of its own: `queued`, `processing`, `succeeded` or
    `failed`. A bad file is `rejected`. If nobody knows whether it is good (no scanner, a limit, a crash), the job
    is `failed`, the file stays in quarantine, and an admin can check it again
    (`POST .../versions/{version_id}/check`).
28. **No file passes without a clear yes.** `MALWARE_SCANNER` is `off` by default, and then every check fails.
    Defender's exit code 2 means "found something" and also "did not work"
    ([Microsoft](https://learn.microsoft.com/en-us/defender-endpoint/command-line-arguments-microsoft-defender-antivirus)),
    so code 0 and the words "found no threats" are both needed. The words are English: on a Windows in another
    language no file passes. `fake` is refused on staging and production.
29. **The virus scan comes first**, before anything opens the file. The page says that `MpCmdRun` needs an
    administrator; on the developer's machine it worked without, on 2026-12-25: a PDF passed in 0.2 seconds, and the
    harmless EICAR test file was found.
30. **The process that opens a PDF** gets one path and its limits, and none of our settings. It limits itself before
    it loads PyMuPDF: `setrlimit` on Linux, a job object on Windows, where it also cannot start another program. It
    answers with a number of pages or a reason from a fixed list; anything else counts as "did not work".
31. **60 seconds, 512 MB and 500 pages.** The plan began with 120 seconds and 1 GB. The 13 PDFs of Part A (up to 213
    pages and 37 MB) need at most 2.2 seconds, and passed with 64 MB too. These limits are only for the check:
    reading the text needs far more (see "Results of Part A"), so Part C sets its own.
32. **The person is checked before the file is read.** The framework reads a form first and asks who is calling
    later. For 50 MB that is too late, so these two routes read their form themselves, after the permission.
33. **The same file is only once in an organization.** The refusal names the document that has it. After a rejection
    it may come again. The file of a rejected version is deleted at once; its row and the reason stay.
34. **A worker without `-Q` listens only to `general` and `notifications`.** The README and Doc 08 said so, but it
    also took `workflow`. The new queue `ingestion` needs a worker of its own.
35. **Every document belongs to one organization.** Doc 03 allowed documents of the platform for everybody. Nobody
    needs them yet, and an empty organization is easy to get wrong.
36. **Manufacturer and model are text**, as on the equipment itself. Doc 07 expected IDs of a catalog that does not
    exist. A document without any counts for all equipment.

Postponed, with the reason:

- **To Part C:** publishing (`POST .../versions/{version_id}/publish`), revoking, and changing the details of a
  document, because they matter only when something can be searched.
- **To Part D:** opening the original, and what to do with attachments and scripts inside a PDF. Until then nobody
  can get a file out again.
- **Before a server is used:** ClamAV. Until then a server cannot accept documents. Also no network for the process
  that opens a PDF; the limits do not block it.
- **Not in this phase:** scanning the photos and files of complaints and jobs (Doc 11 §9.4).

## Consequences

- The backend needs PyMuPDF, ONNX Runtime, NumPy and tokenizers, which are large. They are in a dependency group of
  their own. The embedding model is a file that is not in Git and must be downloaded once.
- **Open for the owner:** the repository has no licence file. Before other people use the app over a network, it
  needs one that fits the AGPL, and a link to the source in the app.
- A new embedding model means that everything is embedded again, and that the threshold is measured again.
