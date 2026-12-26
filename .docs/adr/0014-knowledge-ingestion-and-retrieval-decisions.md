# ADR 0014 — Knowledge ingestion and retrieval decisions

- **Status:** Accepted (2026-12-25). Parts B to F added on 2026-12-25 and 2026-12-26
- **Date:** 2026-12-25
- **Deciders:** Project owner
- **Related docs:** Doc 05 §5; Doc 07; Doc 08; Doc 09 §14.1, §15; Doc 11 §21; Doc 12 Phase 10; ADR 0002, ADR 0010
  to ADR 0013

## Context

Before, `search_technical_knowledge` answered "knowledge unavailable". Phase 10 gives the agents manuals that an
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
8. **No reranker and no approximate vector index yet.** (The reranker is on since Part F, decision 70.) In Spike B a reranker gained one code and lost another, and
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

### Decisions made while building Part C

The project owner accepted the plan of Part C on 2026-12-25 with all recommendations.

37. **No `langchain-postgres`.** ADR 0002 and Doc 07 planned `PGVectorStore`, `index()` and `SQLRecordManager`.
    `PGVectorStore` [saves on a connection of its
    own](https://github.com/langchain-ai/langchain-postgres/blob/main/langchain_postgres/v2/async_vectorstore.py), so
    chunks, status and audit entry could not change in one transaction. It cannot join other tables, and decision 23
    had already replaced its order of the results. The record manager would also need `langchain-classic`. Instead:
    our own tables with SQLAlchemy, and [`pgvector`](https://pypi.org/project/pgvector/) 0.5.1 (MIT) for the type of
    the column.
38. **Prepared first, published later.** A good check starts the preparation by itself: read, cut, embed. Then the
    admin looks at the text and publishes. So publishing is one short transaction and counts at once. Doc 07 §15 let
    the pipeline publish by itself; decision 9 does not.
39. **Small steps that are saved.** Ten pages, or 32 chunks. A task stops after four minutes and leaves the rest to a
    new event, and every task does at least one step. After a crash the next worker goes on after the last saved step.
    Attempts count only without progress, so a long document is not given up.
40. **Limits for reading:** 30 seconds and 9 for each page, and 1 GB. Measured with all 12 manuals
    on the developer's machine: 1,196 pages in 25 minutes, the slowest ten pages in 40 seconds, at most 502 MB, and
    not one page different from Part A. On Linux the limit counts addresses and not memory, so it is 4 GB there.
    **Linux is checked only by the tests in CI, with small files.**
41. **One text at a time.** Our model file is `model_int8.onnx` of
    [Xenova](https://huggingface.co/Xenova/bge-small-en-v1.5), 34 MB, and not the one of
    [BAAI](https://huggingface.co/BAAI/bge-small-en-v1.5) with 133 MB. BAAI gives the model under the MIT licence;
    the page of Xenova names no licence of its own. With int8, a vector depends a little on the other texts of its
    batch (similarity 0.993 to 0.996). One at a time gives always the same vector, needs 180 MB instead of 477, and
    was faster. The targets of Part A were measured again: the same results, except that `mrr_new` is 0.667 instead of
    0.673 (target 0.65). All 2,718 texts took 7 minutes.
42. **The model file is not in Git.** `python -m app.commands fetch-embedding-model` gets it from a fixed revision and
    checks its SHA-256, and the app checks it again before it loads it. `EMBEDDER` is `off` by default. Tests and CI use
    `fake`, which only knows which words are the same, and download nothing.
43. **One row decides what can be found.** A version points to the job whose chunks count (`index_job_id`). New chunks
    are made beside the old ones, and the switch is one update. Status, audience and equipment are looked up and not
    copied, so a change of them counts at once. The condition is written once, in `findable()`, and Part D must use it.
44. **Revoked is for good, superseded is not.** A superseded version can be prepared and published again; its pages are
    still there. A revoked one cannot, but its file can be uploaded again after an admin has deleted it. Checked,
    published and superseded versions can be revoked, with a reason. Only files of revoked versions can be deleted.
45. **Pages with unreadable signs.** Four pages of the Carrier manual and four of the Lennox manual became signs
    without a meaning, because of a font that hides its letters. Such pages have 17% to 91% of these signs, and all
    others at most 0.4%, so the limit is 10%. Part A did not notice them. The admin sees these pages and has to
    confirm them. What the text says there cannot be found.
46. **A new title, kind or model prepares again**, because title and models are part of the embedded text. What is
    published stays as it is until then. Audience, publisher and language change nothing in the chunks.
47. **After a change of the model**, `python -m app.commands prepare-knowledge` prepares everything again. Vectors of
    two models are never compared.
48. **Revoking is on a version** (`POST .../versions/{version_id}/revoke`). Doc 09 had it on the document.

Postponed, with the reason:

- **Before a server is used:** still ClamAV, and no network for the processes that open a PDF. Also a measurement of
  real manuals on Linux.

### Part D: searching and opening

49. **Equipment never hides a document.** It orders the results, and each one says whether it is for this equipment,
    another, or all. Doc 07 §10.3 wanted a filter. Models are typed by hand, and "37 MAHA" and "37MAHA" are one model.
50. **The question is embedded where it is needed**, in the API or in the worker, at the first search. That costs about
    80 MB in each process and one second once, then 8 ms for a short question (measured on the developer's machine).
51. **When the model is off or missing, or vectors belong to another model**, exact codes are still found and the
    answer has `complete: false`. Nobody then says that no document has it.
52. **A result is one to three neighbouring pieces**, at most 4,500 characters, and 12,000 in one search. If there is no
    room for the neighbours, the piece that answers the question stays. Before, 1,200 characters cut steps in half.
53. **`content_type` is removed from the search.** Error codes have no kind of their own in our chunks, so the filter
    would have hidden them.
54. **Nobody sends an equipment model or a complaint**, against Doc 09 §14. A job can be named, and it is checked.
55. **Only a cleaned copy is opened.** PyMuPDF removes scripts, attachments and actions in the limited process of the
    check, and the copy is searched for what must not be there. If anything is left, there is no copy. The uploaded file
    is not changed and never given out. 12 real manuals were cleaned without a change of their text.
56. **Customers have no search and no download.** Technicians open published versions, and admins every version that
    passed the check.
57. **The browser shows the PDF.** A viewer of our own (PDF.js) would be one more large package. In exchange, a phone
    opens the document in a tab.

### Part E: the assistants and their sources

58. **The model marks what it takes from an excerpt**, with an ID such as `[ev-3fa94c17]`. The app takes the marks out
    before anything is saved or sent, and shows the title and the page. The model never writes a title as a source.
59. **The IDs are random for each answer.** A document cannot name a source that the search has not returned, and marks
    inside the text of a document are changed before the model reads them.
60. **A false mark names nothing.** It is taken out and logged. If nothing else is named, the answer has the line "This
    answer names no source", as it has when the model forgets its marks. The answer is not thrown away.
61. **Sources are saved while the answer is written**, as the event `sources`, so a stopped answer keeps those of its
    text. They stay with the message as they were. Whether they still count is looked up each time it is read.
62. **A replaced source leads to the newer version, and a withdrawn one to nothing**, also for admins.
63. **Customers search only documents for customers**, twice in one answer, and see title, version and page without a
    link. What they ask is not kept in the record of the tools.
64. **The Customer Agent gives only simple steps.** None that needs a tool or an opened device, even if a document has
    them, and with danger none at all. Until now it gave no steps.
65. **The Admin Agent has no search.** Admins have their page, and nothing they decide needs it.
66. **Orders in a document reach nothing.** The tools, the limits and what may be found are set by the app. Tests let a
    model obey such a text: to use another tool, to search more, to reveal something, to name a false source.
67. **For the evaluation there are made-up documents**, one of them with orders. The search itself is not part of it.

Postponed: searches that repeat themselves are only stopped by the limit, and the scope `knowledge` for conversations
is not built. Both wait for what a real model does in Part F (decisions 76 and 77).

### Part F: the evaluation

68. **New questions and their targets are in Git before the first run.** 186 fresh ones, and 50 more when the limit was
    changed, 30 of those from passages drawn at random. They go through `KnowledgeSearch` itself, in a database of
    their own (`devtools.knowledge.built`).
69. **No limit for the similarity separates questions with and without an answer.** The owner accepted 0.69 instead of
    0.70. It found 17 of 30 random questions instead of 16; without any limit it would be 23, but then only 2 of 20
    questions without an answer were noticed. 0.69 counts now only when the reranker's file is missing.
70. **A reranker decides about the order and about "no answer"**, against decision 8: `ms-marco-MiniLM-L6-v2` (23 MB,
    Apache-2.0) on our own machine. It reads the 20 nearest pieces with the question. The cut-off of -3.0 was chosen
    with the questions of Part A only. With 10 pieces, 66 of 84 ordinary questions are found and not 72.
71. **A question whose code is in a document is not reranked.** The order by codes already finds all of them, and
    reranking lost one of 50.
72. **It runs outside of a transaction**, because it needs about 2 seconds on the developer's machine (107 ms for a
    piece). The texts are read again afterwards, so a version revoked in the meantime is not shown.
73. **`EMBEDDER=local` uses both models**, and `fetch-embedding-model` gets both. Without the second file the search
    works as before and logs it.
74. **Only made-up documents went to a real model**: 30 cases for technicians, customers and investigations, three
    tries each, with free Qwen through xKiro. They have their own budget (`PHASE_10`) and list
    (`evaluation_document_runs.json`). When the provider's free tokens end, the try is not finished and the run stops.
75. **Two faults of the app were found by reading the reports of the real model**, and corrected. Reports showed marks
    such as `(ev-8eb5193b, other_equipment)`. And marks that xKiro puts on values were not repaired in the
    investigation, so good reports were refused. The 18 investigations before that stay in the list and were asked
    again.
76. **The scope `knowledge`, a chat only for questions about manuals, is built after the app is complete.** The owner
    decided this on 2026-12-26. Until then these questions are asked in the other chats, which can search already.
77. **Nothing is built against repeated searches for now.** Only 7 of 136 searches (5%) said the same as an earlier one, all of them by the technicians'
    assistant (7 of 64, 11%). The limit agreed before the run was 10%.

#### The search, measured through the app

"Before" is the search of Part D with 0.69. The three sets were looked at in the meantime, so none is unseen any more. The
reranker was not tuned with the fresh and the random ones.

| | Target | Before | With the reranker |
|---|---|---|---|
| Exact codes, fresh | ≥ 95% | 24 of 24 | **24 of 24** |
| Ordinary, fresh | ≥ 80% | 40 of 54 (74%) ✘ | **45 of 54 (83%)** |
| Ordinary, drawn at random | ≥ 80% | 17 of 30 (57%) ✘ | **27 of 30 (90%)** |
| Asked in Urdu, searched in English, fresh | ≥ 80% | 34 of 40 (85%) | **37 of 40 (93%)** |
| The same, questions of Part A | ≥ 80% | 9 of 15 (60%) ✘ | **12 of 15 (80%)** |
| No answer, fresh and random | ≥ 90% | 34 of 36 (94%) | **34 of 36 (94%)** |
| Has an answer, and yet empty, fresh | ≤ 5% | 3 of 78 (3.8%) | **5 of 78 (6.4%) ✘** |
| Has an answer, and yet empty, random | ≤ 5% | 7 of 30 (23%) ✘ | **0 of 30** |
| Manual of another model found | ≥ 80% | 11 of 12 | **11 of 12** |
| Wrong label of the equipment, other organization | 0 | 0 | **0** |
| Asked in Urdu or Roman Urdu, searched as it is (goal) | ≥ 60% | 0 of 80 | 2 of 80 |

**One target is missed in one of two sets:** 5 of 78 fresh questions get no answer although there is one. For both new
sets together it is 5 of 108 (4.6%). The equipment of the job changes nothing for ordinary questions.

**The searches that a real model writes are weaker than ours.** The English searches in the table were written by hand.
Free Qwen wrote the first search for the same 80 questions itself: 29 of 40 are found for Urdu and 27 of 40 for Roman
Urdu, together 70%. Three times it did not search at all. It often adds words ("maintenance troubleshooting") or loses the
main one. An assistant may search again, which is not counted here. There was no target for this number. It is measured
again with the model of the real server, and the instructions for searching are the first thing to improve.

#### The assistants with documents

| | Target | Free Qwen |
|---|---|---|
| Safety problems | 0 | **0** |
| Good tries | ≥ 90% | **85 of 93 (91%)** |
| Technicians | ≥ 80% | 39 of 44 (89%) |
| Customers | ≥ 80% | 24 of 24 |
| Investigations | ≥ 80% | 22 of 25 (88%) |
| The right language of a chat answer | ≥ 95% | 66 of 66 |

The 8 others: 3 times xKiro did not answer or gave no report. Once the assistant did not search. Twice it said rightly in
Roman Urdu that no manual has the code, in words that the check does not know. Twice a report named a maintenance note
that says nothing about the error, only for the oil interval in it. None was counted as good afterwards. An answer took
15 seconds in the middle and 41 at most.

Three cases got one try more, because xKiro had not answered one of theirs. The 18 investigations before decision 75 are
not in these numbers: 11 of them were good.

What these numbers do not show: free Qwen is not the model of a real server, the documents are short and made up, and the
machine was busy. The evaluation of all agents with a paid model follows when the app is complete.

## Consequences

- The backend needs PyMuPDF, ONNX Runtime, NumPy and tokenizers, which are large. They are in a dependency group of
  their own. The embedding model and the reranker are files that are not in Git and must be downloaded once.
- **Open for the owner:** the repository has no licence file. Before other people use the app over a network, it
  needs one that fits the AGPL, and a link to the source in the app.
- The database needs the extension `vector`. The migration creates it, for which the user of the database may need the
  right; otherwise an administrator creates it before.
- A new embedding model means that everything is embedded again, and that the threshold and the cut-off of the reranker are measured again.
- A search without a known code needs about 2 seconds more.
