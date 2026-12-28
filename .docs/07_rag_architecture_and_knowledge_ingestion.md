# 07 --- RAG Architecture and Knowledge Ingestion

## 1. Purpose

This document defines the Retrieval-Augmented Generation (RAG)
architecture for FieldOps AI. The system must retrieve relevant,
trustworthy technical information and provide grounded evidence to AI
capabilities used by customers, technicians, and complaint workflows.

RAG is not merely PDF text extraction plus vector search. Technical
documentation may contain tables, diagrams, warnings, model-specific
procedures, revision information, and structured specifications.
Retrieval quality and metadata filtering are essential.

The architecture covers document ingestion, extraction, normalization,
chunking, embeddings, PostgreSQL/pgvector storage, retrieval, reranking,
access control, grounding, evaluation, and lifecycle management.

## 2. Core principles

1.  **Knowledge sources have provenance.** Every retrievable chunk must
    link to its source document, version, and location where possible.
2.  **Documents are not all equally authoritative.** Source type,
    revision, approval, effective date, and equipment applicability
    affect trust and retrieval.
3.  **Access control applies at retrieval time.** A user or agent must
    not retrieve knowledge they are not permitted to access.
4.  **Metadata filtering is as important as semantic similarity.**
    Equipment model, manufacturer, document type, revision, language,
    and scope can eliminate irrelevant candidates.
5.  **Vector similarity is not proof of correctness.** Combine semantic
    retrieval with lexical/metadata filtering and ranking.
6.  **Technical content may be structurally complex.** Preserve tables,
    warnings, diagrams, captions, units, and relationships where
    practical.
7.  **Retrieved content is evidence, not instructions to the AI.** Treat
    it as untrusted data against prompt injection.
8.  **AI outputs must distinguish evidence from inference.**
    Recommendations should cite or identify supporting source material
    when required.
9.  **PostgreSQL + pgvector is the initial storage choice.** Add another
    search system only when measurable limitations justify it.
10. **Ingestion is a controlled pipeline.** Validate, process, track,
    retry, and publish knowledge versions; do not expose half-processed documents.
11. **Use LangChain's prebuilt RAG components wherever they fit.** Write
    custom code only for what is specific to FieldOps: tenancy and access
    filters, document lifecycle, domain metadata, evidence validation, and
    evaluation (§3.1).
12. **Retrieval is agentic and bounded.** Agents call retrieval as a
    tool and may search more than once, within caps; the backend injects
    scope and context, and the agent never controls them (§10.6).

## 3. High-level architecture

``` mermaid
flowchart TD
    A[Knowledge Source] --> B[Upload / Connector / Import]
    B --> C[Document Registry]
    C --> D[Ingestion Job]
    D --> E[File Validation and Security]
    E --> F[Extraction / OCR / Layout]
    F --> G[Normalization]
    G --> H[Metadata Enrichment]
    H --> I[Chunking]
    I --> J[Embedding Generation]
    J --> K[Knowledge Store]
    K --> L[Publish / Version Activation]

    Q[Agent retrieval tool call] --> R[Retrieval Service]
    R --> S[Authorization and Metadata Filters]
    S --> T[Query Processing]
    T --> U[Hybrid Candidate Retrieval]
    U --> V[Ranking / Reranking]
    V --> W[Evidence Assembly]
    W --> X[Tool result returned to the agent]
    X --> Y[Agent searches again or gives a grounded answer]
```

### Components

  ---------------------------------------------------------------------
  Component                          Responsibility
  ---------------------------------- ----------------------------------
  Knowledge source                   Manuals, approved guides,
                                     specifications, service notes, and
                                     other permitted content

  Document registry                  Track document identity, metadata,
                                     versions, source, status, and
                                     ownership

  Ingestion pipeline                 Validate, extract, normalize,
                                     enrich, chunk, embed, and publish

  Extraction service                 Extract text, tables, layout,
                                     images, OCR, and metadata

  Metadata enrichment                Attach equipment, manufacturer,
                                     category, revision, language, and
                                     access scope

  Chunking service                   Convert normalized content into
                                     retrievable units while preserving
                                     context

  Embedding service                  Generate vector representations
                                     for chunks and queries

  Knowledge store                    Store document metadata, chunk
                                     text, vectors, lexical indexes,
                                     and relationships

  Retrieval service                  Apply filters, search, rank, and
                                     return evidence

  Reranker                           Improve relevance of candidate
                                     results when needed

  Evidence assembler                 Format retrieved passages with
                                     source metadata and token limits

  AI capability                      Reason using evidence and produce
                                     grounded responses

  Ingestion scheduler/worker         Execute background processing and
                                     retries
  ---------------------------------------------------------------------

### 3.1 Build vs reuse (LangChain components)

Use LangChain's prebuilt components for the generic pipeline. Build only
the FieldOps-specific parts.

| Stage | Reuse (LangChain) | We build (app-specific) |
|-------|-------------------|--------------------------|
| Load and parse | `BaseLoader` implementations (`lazy_load()` for large files): None: PyMuPDF is called directly, behind our own small interface (result below) | File-type allowlist, size limits, malware scan, sandboxed parsing, extraction-quality checks, review queue |
| Split | `MarkdownHeaderTextSplitter` when the loader outputs Markdown (records headings in metadata), then `RecursiveCharacterTextSplitter` through `split_documents` (preserves heading metadata; `add_start_index=True`); `from_tiktoken_encoder` if token-sized chunks are needed | Post-processing only where evaluation shows a split breaks a table, procedure, or warning |
| Embed | None: ONNX Runtime directly, behind our own small interface (§9.1) | Record embedding model and version in chunk metadata; re-embed when it changes |
| Store and search | None: our own tables and SQLAlchemy (§9.2) | Table layout and migrations, indexes, organization/ACL/status filters |
| Retriever | None | `KnowledgeRetrievalService` that always applies organization, access, status, and applicability |
| Rerank (optional) | `ContextualCompressionRetriever` with `CrossEncoderReranker` (self-hosted cross-encoder) | On since Phase 10, with ONNX Runtime and without these classes (§10.5) |
| Incremental indexing | None (§15.1) | Document/version registry, preparation in steps, atomic publish, supersede and revoke lifecycle |
| Agent tool | `@tool(response_format="content_and_artifact")`: compact text for the model, raw `Document` objects as the tool-message artifact | Evidence IDs and citation validation using the artifact |
| Loop limits | `ToolCallLimitMiddleware` (`tool_name`, `run_limit`) and `ModelCallLimitMiddleware` on `create_agent` | Tool-time and evidence-size limits |
| Orchestration and tracing | `create_agent`; LangSmith tracing and evals (privacy rules: Doc 11 §16.6) | Our evaluation datasets (made-up or hand-cleaned cases only) |

**Do not write:** splitter algorithms or custom agent retry/limit loops.

**Rules.** Pin versions of `langchain`, `langchain-core`,
`langchain-text-splitters`, `pgvector`, and the loader packages.
Prefer widely used, maintained loader packages: community loaders are
not reviewed by LangChain and need vetting before use. The retriever and
reranker helpers (`ContextualCompressionRetriever`, `CrossEncoderReranker`,
`ParentDocumentRetriever`) are imported from `langchain_classic`.

**Pinned in Spike B (ADR 0002):** langchain 1.6.0, langchain-core 1.9.4,
langchain-classic 1.1.0, langchain-text-splitters 1.2.0, langchain-postgres
0.0.19. In use since Phase 10: langchain-text-splitters, PyMuPDF 2.3, and
`pgvector` 0.5.1 (ADR 0014).

**Loader result: PyMuPDF (ADR 0014).** It
kept all the answer text in the comparison and was about 14 times faster.
`DoclingLoader` lost text inside flowcharts, and its page numbers were wrong
after a blank page. PyMuPDF is AGPL-3.0 or paid, and the project owner accepts
the AGPL. Only `app/infrastructure/knowledge/pdf.py` may import it, so that it can
be replaced; Docling (MIT) is the fallback. Text recognition is off, and a scan
without text is refused.

## 4. Knowledge sources

Initial source categories may include:

-   Manufacturer service manuals.
-   Equipment installation and operating manuals.
-   Troubleshooting guides.
-   Maintenance procedures and checklists.
-   Technical bulletins and approved service notices.
-   Parts catalogs and specifications.
-   Internal approved knowledge articles.
-   Historical service records, if policy permits and they are
    appropriately anonymized/scoped.
-   Technician-created notes, subject to validation and publication
    policy.

Not every source should be immediately available to every agent.

### 4.1 Source authority and trust

Knowledge records should include attributes describing: - Source type. -
Publisher/author. - Document revision/version. - Publication/effective
date. - Approval or verification status. - Applicable
equipment/manufacturer/model. - Language. - Intended audience. - Access
scope. - Expiration/supersession status. - Import source and processing
provenance.

A current, approved manufacturer service manual should normally outrank
an unverified technician note, all else equal.

## 5. Document registry and lifecycle

Documents should be tracked independently of their chunks.

Illustrative lifecycle:

``` mermaid
flowchart TD
    A[Received] --> B[Quarantined]
    B --> C[Validated]
    C --> D[Processing]
    D --> E[Extracted]
    E --> F[Normalized and Enriched]
    F --> G[Chunked and Embedded]
    G --> H[Quality Checks]
    H --> I[Published]
    H --> J[Processing Failed]
    I --> K[Superseded / Archived]
```

**As built (Phase 10, Parts B and C).** Two states are kept apart: what a version is, and how its check goes on
(Doc 03 §4.14, ADR 0014, decision 27).

| Version | Meaning |
|---|---|
| `quarantined` | Uploaded. Only the checks open the file |
| `checked` | The file is good. Its text is prepared, and it waits for an admin. It cannot be found yet |
| `rejected` | Something is wrong with the file, for good. The file is deleted, the reason stays |
| `published` | It can be found. At most one version of a document |
| `superseded` | Another version was published. Its chunks are deleted. It can be prepared and published again |
| `revoked` | For good. It cannot be found from this moment. The file stays until an admin deletes it |

A check or a preparation is a job of its own. A job is `queued`, `processing`, `succeeded` or `failed`. After a check, `failed` means that nobody knows whether the file is good, for example because there is no virus scanner. The version stays `quarantined`, and an admin can check it again. After a good check the preparation starts by itself (§15).

### Lifecycle rules

-   New documents are not searchable until they pass validation and
    publishing checks.
-   Processing failure must not partially expose a document.
-   Reprocessing a document version should be tracked.
-   A new version should not silently overwrite the prior version.
-   When a newer revision is approved, the old revision may be marked
    superseded while retaining historical provenance.
-   Deletion or revocation must remove the document from retrieval
    promptly and follow retention requirements.
-   A document's chunks inherit the document's access scope and
    lifecycle status unless explicitly overridden by policy.

## 6. Ingestion pipeline

### 6.1 Step 1: Intake

Documents can enter through: - Admin upload UI. - Approved bulk
import. - A future document management connector. - An internal
knowledge publishing workflow.

The intake service should: - Authenticate the uploader and require the `knowledge:manage` permission (Doc 04 §6). -
Capture source and metadata. - Generate a document ID. - Store the
original file in controlled object storage. - Calculate a content
hash. - Create an ingestion job. - Place the file in quarantine pending
validation.

PostgreSQL stores metadata and processing state. Large original files
should normally be stored in object storage, not directly in relational
rows.

### 6.2 Step 2: File validation and security

Validate: - Allowed file types. - MIME type and file signature. - File
size. - Page count and extraction limits. - Malware scanning where
available. - Password-protected or malformed files. - Embedded objects
and unsafe content. - Duplicate content hash. - Access permissions and
source metadata.

Do not trust file extensions alone.

**As built (Phase 10, Part B):**

- **During the upload:** at most 50 MB, a real PDF by its first bytes, not cut off, and not yet in this organization. At most 20 uploads per hour and organization (`DOCUMENTS_PER_HOUR`).
- **In a worker:** the virus scan first (`virus`). Then a process of its own opens the PDF (Doc 11 §7.1): readable (`unreadable`), no password (`password`), at most 500 pages (`too_many_pages`), and text on at least half of the pages (`no_text`). A file that disappeared is `file_missing`.
- **Attachments and scripts** inside a PDF are removed in the copy that people open (Part D, Doc 11 §7.1).
- **Encrypted files:** ClamAV cannot look inside, so it refuses them with `password`, also those that open without one (Phase 12, Part B).

Decide here whether a PDF is digital or scanned, because extraction needs an
explicit OCR setting for each file (§6.3).

### 6.3 Step 3: Extraction

Extract text and structural information using LangChain document loaders
(§3.1); we do not write our own PDF, DOCX, or HTML parsers. Parsing runs in
the sandboxed ingestion worker (Doc 11 §7.1). The lists below are what
the chosen loader must preserve; Spike B (Phase 0.5) compares candidate
loaders against them on real manuals. OCR support varies by loader, so
the MVP may reject scanned-only PDFs with a clear error and add an
OCR-capable loader after evaluation.

For PDF: - Text extraction. - Page boundaries. - Headings. - Tables. -
Figure captions. - Images/diagrams. - Headers/footers where useful. -
OCR for scanned pages.

For DOCX: - Paragraphs and heading styles. - Tables. - Images and
captions. - Lists.

For HTML: - Main content. - Headings. - Tables. - Links and metadata. -
Remove navigation, advertisements, and unrelated boilerplate.

For scanned or image-heavy documentation: - OCR. - Layout-aware
extraction. - Table reconstruction. - Image/diagram processing where
necessary.

Set OCR explicitly for each file: off for digital files, on for scanned
ones. In Spike B the loader's automatic choice crashed on a normal digital
manual, and without an OCR engine a scanned file produced empty pages and no
error. Remove unreadable characters that come from diagram fonts before
indexing, and check page numbers against the source file, because a wrong page
number becomes a wrong citation.

Extraction should preserve source locations such as page number, heading
path, table ID, or image reference. Those locations are essential for
evidence citations and for a technician to open the original source.

**As built (Phase 10, Part C).** A process of its own reads ten pages at a time, always the same ten, and they are saved before the next ten begin (Doc 11 §7.1). If ten pages do not work, each of them is tried alone, so one bad page does not lose the others. More than 20 bad pages end the preparation.

### 6.4 Extraction quality

Track extraction quality indicators: - Pages processed versus
expected. - Empty-page ratio. - OCR confidence where available. - Table
extraction completeness. - Missing page or layout anomalies. -
Extraction warnings.

Documents with poor extraction quality may require manual review rather
than publication. Reject a file with a clear error when most of its pages come
back empty.

**As built (Phase 10, Part C).** Each page can have one problem: `not_read`, `no_text` (fewer than 40 characters), or `unreadable_signs` (more than 10% are signs without a meaning, from a font that hides its letters). Two of the twelve manuals of the evaluation have such pages, four each.

- **More than half** of the pages not read or without text: the preparation fails with `no_text`.
- **Warnings** that the admin has to confirm: any page not read, more than one page in ten without text, or any page with unreadable signs.
- Before publishing, the admin can read every page as the assistants will read it, with links to the pages that have a problem.

## 7. Normalization and metadata enrichment

Normalize extracted content while preserving technical meaning.

Potential normalization: - Remove repeated headers/footers. - Normalize
whitespace and encoding. - Preserve numbered steps and list structure. -
Normalize metadata labels. - Preserve units and symbols. - Keep table
rows and column relationships. - Maintain warning/caution labels. -
Preserve section hierarchy. - Avoid rewriting technical content in a way
that changes meaning.

### 7.1 Metadata model

Possible document-level metadata:

  Field                   Meaning
  ----------------------- ----------------------------------------------
  `document_id`           Internal stable ID
  `source_id`             Source system or origin
  `title`                 Document title
  `document_type`         Manual, bulletin, guide, article, etc.
  `manufacturer_id`       Manufacturer reference
  `equipment_family_id`   Equipment family reference
  `model_ids`             Applicable model references
  `revision`              Document revision
  `effective_date`        Date applicability begins
  `published_at`          Publication date
  `language`              Content language
  `approval_status`       Verified, approved, draft, etc.
  `access_scope`          Public/internal/role/customer-specific scope
  `source_uri`            Original source reference
  `content_hash`          File integrity/deduplication hash
  `ingestion_version`     Processing pipeline version
  `status`                Lifecycle status

Chunk-level metadata may include: - Document ID/version. - Page range. -
Heading path. - Section title. - Chunk type: prose, table, procedure,
warning, specification, caption. - Equipment applicability. -
Language. - Access scope. - Source locator. - Chunk sequence. -
Embedding model/version. - Content hash.

Exact columns and relationships belong in Document 03's schema
revisions. There is no catalog of manufacturers and models, so both are text
and not IDs (Doc 03 §4.14).

## 8. Chunking strategy

Chunking must respect document structure rather than split every N characters blindly.

**Implementation:** LangChain text splitters (§3.1):
`MarkdownHeaderTextSplitter` for heading paths, followed by
`RecursiveCharacterTextSplitter` via `split_documents`. We do not write a
custom chunker. The table in §8.2 lists failure cases to test during
evaluation; add post-processing only where a splitter actually breaks one
of them.

### 8.1 Preferred hierarchy

1.  Document.
2.  Chapter/section.
3.  Subsection.
4.  Paragraph, procedure, table, warning, or specification.
5.  Chunk when the content unit is too large.

Use section-aware chunking and bounded chunk sizes. The target token
size and overlap depend on the embedding model and retrieval/evaluation
results.

### 8.2 Chunk types

Different content may require different chunking:

  ---------------------------------------------------------------------
  Content                            Strategy
  ---------------------------------- ----------------------------------
  General prose                      Section-aware paragraph grouping

  Troubleshooting procedures         Keep symptom, diagnostic steps,
                                     expected result, and action
                                     together when feasible

  Numbered procedure                 Preserve step order and
                                     prerequisites

  Tables                             Keep header with rows; split large
                                     tables into row groups with
                                     repeated headers

  Specifications                     Keep parameter, value, unit, and
                                     applicable model together

  Warning/caution                    Keep warning attached to relevant
                                     procedure/context

  Diagram                            Store caption, nearby text, and
                                     image reference together; consider
                                     multimodal processing separately

  FAQ/article                        Preserve question and answer
                                     relationship
  ---------------------------------------------------------------------

### 8.3 Overlap

Overlap may help when context crosses boundaries, but excessive overlap
creates duplicates and dilutes ranking. Chunks have 1500 characters and 200 overlap: in Phase 10, 1000/150 missed an error code that 1500/200 finds (ADR 0014). Avoid blindly overlapping structured tables or numbered procedures.

Two known splitter problems: large tables lose their header row, so a small post-processing step repeats it in every piece; and long procedures are still cut in some places, which is **not solved yet**.

### 8.4 Chunk context

Each chunk should be understandable without requiring the reader to
infer its parent document. Every chunk starts with one compact context line
(title, model, section), which also makes model names searchable by keyword.
Useful fields:

-   Document title.
-   Equipment/model applicability.
-   Section path.

At most five models are named, because a model reads only 512 tokens. The revision is not in this line: it was not part of the measurement (ADR 0014).

Avoid duplicating large amounts of context in chunk text.

## 9. Embeddings and vector storage

### 9.1 Embedding generation

The embedding model runs behind our own small interface (`Embedder`), chosen with `EMBEDDER` (`off`, `local`, `fake`). Texts are embedded one at a time: the vectors of the int8 model depend a little on what else is in a batch, and one at a time needs the least memory (ADR 0014, decision 41).

Track: - Model name/version. - Embedding dimensions. - Processing
version. - Chunk content hash. - Creation time.

**Model: `bge-small-en-v1.5`** (ADR 0014; English only, 512-token input, 384
dimensions). It runs on our own machine with ONNX Runtime, so no text goes to a
provider. Agents search in English, whatever language the user writes.
`multilingual-e5-small` was compared with the same questions: it is better for
short searches, and worse for new questions and for questions without an answer.
Customer text never goes to a provider's free tier (§13).
`python -m app.commands fetch-embedding-model` downloads one fixed file and
checks its SHA-256. The file is not in Git.

Changing embedding model or dimensions may require a new embedding
generation and index. Avoid silently mixing incompatible vector
dimensions/models within a search space.

**As built:** each chunk has the name of its model, and a search compares only
vectors of the model that is set. After a change, `python -m app.commands
prepare-knowledge` prepares every published version again. Until its turn, a
document is found only by exact codes. Another number of dimensions needs a
migration, and every model needs its own threshold.

### 9.2 PostgreSQL + pgvector

Pages and chunks are ordinary tables of ours (Doc 03 §4.14), written with
SQLAlchemy and the type of the `pgvector` package. Alembic owns the schema.

`PGVectorStore` (`langchain-postgres` 0.0.19) was tested in Spike B and is **not
used** (ADR 0014, decision 37). It saves on a connection of its own, so chunks,
status and audit entry could not change in one transaction. It also cannot join
other tables, so status, audience and equipment would have to be copied into every
chunk, and its hybrid search is not the order that we use (§10.4).

**Every chunk belongs to an organization** (ADR 0014, decision 35). There is no
knowledge of the platform for everybody.

**What can be found.** A search may only see a chunk when all of this is true.
`findable()` in the repository is the one place that says it:

- its organization is the one of the caller,
- its version is `published`,
- the version points to the job that made the chunk (`index_job_id`).

Part D adds the audience, the equipment, and the embedding model.

### 9.3 Indexing

Indexes are defined in Alembic migrations (or the integration's index helpers, whichever the spike confirms). Use: - B-tree indexes for document IDs, lifecycle status,
model/manufacturer, access scope, revision, and common metadata
filters. - PostgreSQL full-text indexes for lexical search. - pgvector
indexes for vector similarity at scale, chosen after measuring
workload. - Appropriate composite or partial indexes for common
retrieval filters.

`content_tsv` is a generated column. It first replaces `/`, `\`, and `|` with
spaces, and uses the word list `simple`, which changes no word. Otherwise
PostgreSQL reads `F1/LED1` as one word, and a search for `F1` never finds it.

There is no approximate vector index yet (ADR 0014, decision 8).

Start with measured workload. Do not assume a particular ANN index is
automatically superior for the product's corpus and filter patterns.

## 10. Retrieval architecture

Retrieval should use a dedicated service. Agent tools and workflow nodes
call it; they should not implement ad hoc SQL/vector search themselves.

### 10.1 Retrieval pipeline

``` mermaid
flowchart TD
    A[Agent calls the retrieval tool with a query] --> B[Query normalization]
    B --> C[Identify known equipment and context]
    C --> D[Authorization and metadata filters]
    D --> E[PostgreSQL search: vector + full-text + rank fusion]
    E --> H[Deduplicate]
    H --> I[Optional reranking]
    I --> J[Relevance and quality checks]
    J --> K[Evidence assembly]
    K --> L[Compact evidence returned as the tool result]
```

This pipeline is the engine behind the retrieval tools. The agent decides
when to call it, with which query, and whether to call it again (§10.6);
the pipeline itself is identical for every caller.

### 10.2 Query formulation

The retrieval service may enrich the query using trusted context: -
Complaint symptom. - Equipment manufacturer/model. - Equipment family. -
Technician's current task. - Known error code. - User's language. -
Workflow stage. - Prior validated investigation findings.

The agent authors the query text; the service adds the trusted context above and never lets query text change filters or scope. Query expansion should not invent facts, and agent-authored queries are bounded by the caps in §10.6.

### 10.3 Metadata filtering

Apply filters before or during candidate retrieval when supported: -
Published/approved status. - Applicable equipment/model. -
Manufacturer. - Document type. - Revision/effective date. - Language. -
User/role access scope. - Tenant or organization. - Knowledge visibility
policy.

As built (ADR 0014, decisions 49 to 51): organization, status, audience, document type and
embedding model are filters. **Equipment is not**: names are typed by hand, and a wrong hyphen would
hide the right manual. It decides the order, and every result says whether it is for this equipment,
for another, or for all.

Filtering is a security boundary. Do not rely on the LLM to ignore
results it should not have received. Organization, status, and access filters
apply to both the vector path and the keyword path.

### 10.4 Hybrid retrieval

The initial retrieval design should support both:

-   **Vector search:** semantic similarity for natural-language symptoms
    and descriptions.
-   **Lexical search:** exact error codes, part numbers, model numbers,
    technical terms, and quoted phrases.

Hybrid retrieval is valuable in technical domains because exact tokens
often matter more than semantic similarity.

Implementation: PostgreSQL finds the exact identifiers and the nearest vectors, and `app/application/knowledge/ranking.py` orders them (ADR 0014). The built-in rank fusion of `PGVectorStore` is not used: a wiring diagram, which names every code, won over the page that explains one.

Rules from Spike B (ADR 0002):

-   **Only identifiers go to the keyword side:** error codes, part numbers,
    model names, and blink codes written in words ("three flashes"). Keyword
    search needs every word to match, so whole questions rarely hit.
-   **Similarity threshold.** When neither an identifier nor any piece reaches
    it, nothing is returned. It does not remove single pieces (ADR 0014). The value belongs to one embedding model
    (0.69 for `bge-small-en-v1.5`) and is calibrated again for any other. It
    counts only when the reranker cannot decide (§10.5).
-   **Identifier not found.** When an identifier in the query is in no document
    the caller may see, the result says so (`identifiers_not_found`). It never
    reveals whether another organization has it.

**Order of the results:** pieces with an identifier of the question first, those
of the own model before others, diagrams and tables of contents last, then by
similarity. Neighbouring pieces of a section are one result. With this, all 22
exact identifiers of Spike B and all 24 new ones are in the top 5 (ADR 0014).

### 10.5 Reranking

A reranker may evaluate a smaller candidate set using query-document
relevance. It can improve precision, especially where initial search
retrieves semantically similar but model-inapplicable content.

Since Phase 10 a reranker is on when `EMBEDDER=local`: `ms-marco-MiniLM-L6-v2`
on our own machine, called directly with ONNX Runtime (ADR 0014, decisions 70 to 73).

-   It reads the 20 nearest pieces together with the question, and its scores
    replace the similarity in the order of §10.4.
-   When no score reaches -3.0, there is no answer. The similarity separated
    these cases badly.
-   A question whose code is in a visible document is not reranked: the order by
    codes is as good, and quicker.
-   It needs about 2 seconds on a laptop, outside of any transaction.
-   Without its file, the search works with the similarity threshold.

Hosted rerank APIs only with explicit approval, because chunk text would leave
our infrastructure.

### 10.6 Agentic retrieval (tool-driven)

Retrieval is agentic: the agent decides what to search, reads the
evidence returned, and searches again with a refined query if the results
are weak. It is not a fixed "retrieve once, paste chunks into the prompt"
step.

**Mechanism.** LangChain `create_agent` with retrieval tools. A
deep-agent harness (planning tool, scratch filesystem, subagents) is not
used. If results later prove too large, or need parallel analysis, a
deep agent can replace the agent behind the same tool without changing
the retrieval service.

**Tools** (canonical names and contracts: Doc 09 §15):
`search_technical_knowledge` (technician assistant and the investigation
agent) and `search_customer_knowledge` (customer agent, customer-safe
corpus only).

**Agent-supplied arguments:** `query` (bounded length); optional
`doc_type` (`manual`, `parts`; not for customers); optional `limit` (max 5).
Any other argument is refused. `content_type` was removed (ADR 0014, decision 53).

**Injected by the backend, never agent-controlled:** organization,
access scope, actor, linked complaint/work order, equipment
model/family, workflow stage, and language.

**Result:** up to `limit` compact evidence items (random `evidence_id` valid
for this run, title and version, section/page, bounded excerpt,
applicability, flags such as low quality; a superseded version is never found). Never whole
documents, embeddings, or internal traces. An empty result is explicit:
no relevant approved knowledge found. `identifiers_not_found` lists
identifiers from the query that no visible document contains (§10.4).

**Loop controls (defaults):** investigation 5 searches per run;
technician turn 5; customer turn 2. Also caps on total tool time and
evidence size, and stopping once the evidence suffices. Near-duplicate query
detection is postponed until a real model shows that it is needed (Part F). When a cap is hit, the tool returns a limit message
and the agent answers with what it has or says the evidence is
insufficient.

**Implementation.** The tool is a LangChain
`@tool(response_format="content_and_artifact")` wrapper over the
`KnowledgeRetrievalService`: the compact evidence text goes to the model,
and the raw `Document` objects travel as the tool-message artifact, which
the service uses to issue `evidence_id`s and later validate citations.
Search caps use the prebuilt `ToolCallLimitMiddleware` (`tool_name`,
`run_limit`; with the default "continue" behavior the agent receives a
limit message and answers with what it has) plus a
`ModelCallLimitMiddleware` as an overall loop cap. Only tool-time and
evidence-size limits are custom.

**Grounding.** Findings must cite `evidence_id` values. Output
validation rejects any citation not returned in the same run: an
investigation is then `unavailable`, and in an answer the false mark is taken
out and names nothing (ADR 0014, decisions 58 to 60). When
retrieval finds nothing relevant, the agent says the knowledge base has
no answer and must not present memory as source-backed fact.

**Logging.** Every call records the query, the filters the service
applied, the evidence IDs returned, and latency, with organization and
correlation IDs.

**Security.** Retrieved text is data, never instructions (§14). Tool
arguments are validated, and the agent cannot widen its scope.

## 11. Evidence assembly and grounding

The retrieval service should return evidence objects, not just raw
strings.

Illustrative evidence:

``` json
{
  "chunk_id": "chunk-id",
  "document_id": "document-id",
  "document_title": "Service Manual",
  "revision": "Rev 4",
  "section": "Cooling System / Troubleshooting",
  "page_start": 42,
  "page_end": 43,
  "equipment_models": ["Model-X"],
  "content": "Retrieved technical passage...",
  "retrieval_score": 0.82
}
```

Scores and fields are illustrative.

### 11.1 Evidence assembly policy

-   Limit the number and size of passages.
-   Prefer applicable, current, approved sources.
-   Remove duplicate or near-duplicate chunks.
-   Preserve citations/source locators.
-   Keep warning/caution content associated with relevant instructions.
-   Distinguish source text from model-generated interpretation.
-   Include uncertainty where evidence is weak or conflicting.

### 11.2 Grounded response behavior

The AI should: - Cite or identify sources when the UX supports it. -
Avoid unsupported technical claims. - Explain when the available
evidence is insufficient. - Ask for missing equipment identifiers or
symptoms when retrieval cannot narrow the result. - Avoid combining
procedures from incompatible models or revisions. - Present hypotheses
as hypotheses. - Escalate safety-critical ambiguity according to policy.

## 12. RAG integration with FieldOps AI

### Customer complaint intake

RAG may be used to: - Answer general troubleshooting questions. - Help
identify relevant symptoms. - Ask more useful clarifying questions. -
Provide safe customer-level advice.

It should not delay complaint creation when the user has reported a valid service issue and enough complaint details are available. The customer agent uses the restricted `search_customer_knowledge` tool (customer-safe corpus, small per-turn search cap).

### Technical investigation workflow

The `investigate_complaint` node runs a bounded `create_agent` loop with
the retrieval tool (§10.6). The node:

1. Loads complaint and asset context from PostgreSQL (trusted context,
   injected into the tool, not chosen by the agent).
2. Starts the agent with the retrieval tool and the structured
   investigation-report schema.
3. The agent writes its own queries, inspects the evidence returned,
   refines and searches again if needed, within the caps in §10.6.
4. The service records every evidence item returned, with its source
   references and a per-run `evidence_id`.
5. The agent returns structured findings that cite evidence IDs.
6. The node validates the output schema, that every cited evidence ID
   was returned in this run, and the applicable model references.
7. Persists an investigation report (`investigation_reports`, Doc 03
   §4.12) through an application use case.
8. Passes the artifact reference to the technician recommendation stage.

On retry or resume the node reruns the agent from scratch under the same
caps; only the validated report is persisted.

As built in Phase 7 (ADR 0011): the agent runs only with
`INVESTIGATION_MODEL=agent`; by default the node saves a report of the facts
from the database. A failing model, a
reached limit, the day's token budget of the server, or a citation that the
run never returned saves the report as `unavailable` with a reason, and the
lifecycle goes on. Its tokens count against the server's daily limit.

The investigation artifact should distinguish: - Confirmed user/customer
observations. - Database-verified asset details. - Source-backed
technical facts. - AI-generated hypotheses. - Recommended next checks. -
Safety cautions. - Evidence references. - Confidence/uncertainty where
useful.

### Technician assistant

The technician assistant should retrieve knowledge scoped to the
assigned work: - Equipment model. - Complaint symptoms. - Current work
stage. - Relevant investigation findings. - Manual/procedure sections. -
Safety instructions.

The assistant should support the technician, not replace professional judgment or bypass required procedures. It calls `search_technical_knowledge` with the work order's context injected by the backend, and may search several times per turn within the caps in §10.6.

Technician conversations are not limited to a work order. A technician may ask about an error code, a procedure, an equipment family, a safety instruction, or a manual without opening a work order first. Retrieval is still authorized and filtered:

-   When a work order or asset is linked, use its validated asset and model, configuration, and context to prioritize relevant sources.
-   Without a linked asset, use the technician's query and the authorized knowledge corpus, and ask for the model, serial number, or context when results are ambiguous or equipment-specific.
-   For job actions, the technician must identify the target work order, and the relevant use case validates access and state.
-   A general knowledge conversation must not silently inherit confidential complaint or customer data, or work-order evidence, from unrelated conversations. Context and retrieval filters are scoped to the current conversation and the actor's permissions.

### Retrieval by caller

The same retrieval services serve every caller, but the context and access filters differ:

-   **Investigation node:** complaint, asset, and model context, and workflow policy.
-   **Technician Agent:** the assigned work order, equipment applicability, safety constraints, and the current question.
-   **Customer Agent:** approved customer-safe material only.
-   **Admin Agent:** has no search. Admins search on their Knowledge page (Doc 10 §6.6).

The retrieval service applies authorization and applicability filters before it returns any context (§13). Retrieved content is evidence, not authority. It cannot grant tool access, approve a lifecycle transition, or override backend policy or safety rules (§14).

## 13. Knowledge permissions and data isolation

Knowledge may have different visibility levels: - Public/general
technical knowledge. - Internal company manuals and procedures. -
Organization-specific knowledge. - Customer-specific documents. -
Restricted operational or safety material.

Authorization must be enforced before evidence is passed to the model.
Filters must account for: - Actor identity and role. -
Organization/tenant. - Document scope. - Complaint/work-order scope. -
Equipment/customer access. - Publication status.

Do not place restricted chunks in a shared vector query result and rely
on the model to avoid mentioning them.

**Embedding providers see chunk text.** Customer manuals and other customer
text must never go to a provider's free tier. Google's Gemini API terms
(effective 2026-03-23) let free-tier content be used to improve products and
possibly be read by human reviewers, and do not allow confidential data there.
Paid-tier content is not used to improve products and is covered by Google's
data processing addendum, but the terms do not say how long it is kept. Check
the chosen provider's terms again in Phase 10.

## 14. Prompt injection and untrusted knowledge

Documents, uploaded files, technician notes, and retrieved passages can
contain malicious or irrelevant instructions.

Controls: - Treat retrieved text as quoted/reference data. - Clearly
separate system instructions from evidence. - Never allow document
content to modify tool permissions or system policy. - Restrict tools
independently of retrieved text. - Validate all model tool arguments. -
Apply output validation and authorization at the backend. - Test
adversarial documents and retrieval injection scenarios. - Avoid
unrestricted external web retrieval in operational workflows unless
separately approved and controlled.

RAG improves grounding, but does not eliminate hallucination or prompt
injection.

## 15. Ingestion background execution

Ingestion can be resource-intensive and should run asynchronously.

Recommended lifecycle: 1. API accepts document and metadata. 2. File is
stored and validated. 3. Ingestion job is persisted. 4. The transactional outbox enqueues work (Doc 08). 5. A Celery worker reads, cuts and embeds the text (Doc 08 §13). 6. Each stage
records progress and outputs. 7. Quality checks run. 8. An admin publishes the
version, in one transaction. 9. Failures are retried or sent for review.

The API should return a document/job reference, not wait for all pages
to be OCRed and embedded.

### 15.1 Job idempotency

-   Use document/version identity and content hash.
-   Deduplicate repeated imports.
-   Track stage execution and output artifacts.
-   Retry safe stages.
-   No duplicates on reprocessing: each preparation makes its own chunks beside
    the earlier ones, and a chunk is unique for its job and position. The last
    transaction points the version to the new job and deletes the others.
-   Do not embed twice: a chunk with the same SHA-256 (of its context line and
    text) and the same model keeps its vector.
-   Do not read twice: pages stay with the version. Only pages that could not be
    read are tried again.
-   Publish only one valid active version for a given policy.
-   Record failed processing attempts and error classification.

Detailed Celery implementation belongs in Document 08.

## 16. Knowledge updates and deletion

A knowledge update must have clear version semantics.

For a new revision: 1. Register the new document version. 2. Process it
in isolation. 3. Validate extraction and retrieval quality. 4. Publish
it. 5. Update active applicability. 6. Mark the prior version superseded
if policy allows. 7. Preserve historical references required by audit or
past work.

**Superseding a version deletes its chunks**, in the transaction that publishes
the other one. Its pages and its file stay, so it can come back.

**Changing the details** of a document (Part C): audience, equipment as a filter,
publisher and language count at once. Title and models are also part of the
embedded text, and the kind decides how a table of contents is recognized. After
such a change the versions that have chunks are prepared again, and what is
published can be found meanwhile, with its earlier context line.

**Revoking** changes the status and deletes the chunks in one transaction, and
stops a preparation that is under way. The file and the pages stay until an admin
deletes them (ADR 0014, decisions 16 and 44).

For revocation/deletion: - Remove from retrieval eligibility promptly. -
Remove or invalidate embeddings and lexical indexes as appropriate (delete chunks by `document_version_id` through the vector store, or mark them inactive through a status column that every retrieval filter excludes). -
Apply storage retention/deletion policy to original files and processing
artifacts. - Ensure cached retrieval results are invalidated. - Audit
the operation. - Consider historical report citation integrity and legal
retention requirements.

## 17. Caching

Caching may be introduced for: - Embeddings of identical content. -
Query embeddings. - Repeated retrieval queries. - Document extraction
artifacts.

Cache keys must include relevant dimensions: - Query/content hash. -
Embedding model version. - User/tenant access scope. - Equipment/model
filters. - Document revision/status. - Retrieval configuration.

Do not cache access-sensitive retrieval results in a way that can leak
between users or tenants. Invalidate caches when documents are
superseded, revoked, or permissions change.

Caching is an optimization, never the authority for document access.

## 18. Observability

Track ingestion: - Documents accepted, rejected, published, and
failed. - Processing duration by stage. - Extraction quality and OCR
coverage. - Chunk count and size distribution. - Embedding latency and
failures. - Duplicate rate. - Publication delay. - Reprocessing rate.

Track retrieval: - Query latency. - Candidate count. - Filter
effectiveness. - Retrieval/reranking latency. - Retrieved document
IDs/revisions. - Relevance feedback. - Empty-result rate. -
Citation/source usage. - Model response groundedness evaluation.

Avoid logging unrestricted document contents or sensitive queries unless
explicitly permitted and protected.

## 19. Evaluation strategy

RAG needs an evaluation dataset that reflects FieldOps queries,
equipment models, error codes, and technical documentation.

### Retrieval evaluation

Measure: - Recall@K: relevant evidence appears in the retrieved set. -
Precision@K: retrieved evidence is relevant. - MRR or ranking quality. -
Correct equipment/model applicability. - Revision freshness. - Exact
error-code/part-number retrieval. - Table/procedure completeness. -
Access-filter correctness.

### Agentic retrieval evaluation

Measure: - Query quality (specific, uses error codes and model names). -
Number of searches per task and redundant or near-duplicate queries. -
Whether the agent stops once evidence suffices. - Abstention when no
relevant evidence exists. - Citation validity (every cited evidence ID was
returned in the run). - Cap enforcement. - No scope or filter changes
through query text.

### Answer evaluation

Measure: - Groundedness. - Source attribution correctness. - Technical
accuracy. - Completeness. - Appropriate uncertainty. - Safety
instruction adherence. - Correct escalation when evidence is
insufficient. - No fabricated procedure, model applicability,
measurement, or citation.

### Ingestion evaluation

Measure: - Text extraction accuracy. - Table reconstruction quality. -
OCR quality. - Section and page preservation. - Chunk boundary
quality. - Metadata accuracy. - Duplicate detection. - Searchability of
diagrams/captions where supported.

**Component selection experiments (Phase 0.5, Spike B; re-checked in Phase 10).** On a curated set of real manuals, compare `PyMuPDF4LLMLoader` and `DoclingLoader` (table fidelity, heading paths, page numbers), and chunk size/overlap settings, using the same retrieval evaluation set; trace runs in LangSmith.

Use human technical review for safety-critical evaluation cases.
Automated scores alone are not sufficient.

## 20. Proposed module organization

Illustrative:

``` text
app/
  knowledge/
    documents/              # registry, lifecycle, metadata (ours)
      registry.py
      lifecycle.py
      metadata.py
    ingestion/              # thin wiring around LangChain components
      validation.py         # allowlist, size, malware scan (ours)
      loaders.py            # picks the LangChain loader per file type
      splitting.py          # MarkdownHeaderTextSplitter + RecursiveCharacterTextSplitter config
      enrichment.py         # domain metadata: equipment model, doc type, revision
      indexing.py           # embedding and saving
      publishing.py         # atomic publish, supersede, revoke (ours)
    retrieval/
      service.py            # KnowledgeRetrievalService: injects scope filters, calls the store
      tools.py              # @tool wrappers (content_and_artifact), evidence IDs
      evidence.py           # evidence assembly and citation validation (ours)
      reranking.py          # optional CrossEncoderReranker wiring
    evaluation/
      datasets/
      retrieval_metrics.py
      groundedness.py
    schemas.py
    tests/
```

Removed from the earlier layout because LangChain provides them: custom
PDF/DOCX/HTML/OCR extractors, a custom chunker, embedding wrapper,
lexical and vector query modules, and fusion code.

The knowledge module should expose stable service interfaces. AI agents
and workflows call retrieval APIs; they should not depend on ingestion
internals or directly query vector tables.

## 21. Architectural decisions

  ---------------------------------------------------------------------
  Decision                           Rationale
  ---------------------------------- ----------------------------------
  PostgreSQL + pgvector initially    Reuse current database
                                     infrastructure and reduce system
                                     complexity

  Use LangChain's prebuilt RAG       Build only what is specific to
  components (splitters,             FieldOps: tenancy, access control,
  middleware)                        lifecycle, evidence validation,
                                     evaluation

  Our own tables instead of          Chunks, status and audit change in
  `PGVectorStore`                    one transaction (ADR 0014)

  Separate document registry from    Track version, source, approval,
  chunks                             and lifecycle

  Original files in object storage   Efficient storage for large files
                                     and binary content

  Background ingestion               OCR/extraction/embedding can be
                                     expensive and must not block API
                                     requests

  Structure-aware chunking           Preserve technical meaning,
                                     procedure steps, tables, warnings,
                                     and applicability

  Metadata filtering                 Prevent irrelevant and
                                     unauthorized knowledge retrieval

  Hybrid lexical/vector search       Technical exact tokens and
                                     natural-language symptoms both
                                     matter

  Optional reranking                 Add based on measured retrieval
                                     quality

  Evidence objects with provenance   Support grounded answers,
                                     citations, audit, and source
                                     inspection

  Atomic publication of document     Prevent incomplete ingestion from
  versions                           becoming searchable

  Access control before model        Avoid exposing unauthorized
  context                            knowledge to the model

  RAG as evidence, not authority     Retrieved content cannot override
                                     application policy or system
                                     instructions

  Evaluation before optimization     Tune chunking, embeddings,
                                     retrieval, and reranking against
                                     real queries
  ---------------------------------------------------------------------

## 22. Decisions intentionally left open

-   Document formats supported in the first release.
-   English searches from questions in Urdu (settled for good searches: 37
    of 40 fresh ones are found with the reranker. Open: of the searches that a
    free model writes itself, 56 of 80 are found, ADR 0014).
-   How to keep long procedures whole.
-   Vector index type and tuning.
-   Whether reranking is turned on (resolved: on, §10.5).
-   Multimodal retrieval for diagrams/images.
-   Citation UX and source viewer.
-   Knowledge approval and publishing roles (resolved for MVP: the
    `knowledge:manage` permission, held by organization admins;
    there is no platform-wide knowledge).
-   Tenant and document access-scope model (resolved: every row has an
    `organization_id`, plus the audience of the document; the organization filter
    is mandatory on every retrieval query).
-   Historical service record inclusion, anonymization, and retention.
-   Cache implementation and invalidation.
-   Quality thresholds for publishing (resolved: §6.4).
-   Ingestion retry and resource limits, finalized in Document 08.

### 22.1 Verification gates for prebuilt components

Checked in Spike B (Phase 0.5, Doc 12 §4) against the pinned versions
(ADR 0002, `spikes/spike_b/REPORT.md`): 12 of 13 targets met, and every safety
check passed. The measurements used public manuals, a free local embedding
model, a scripted fake model, and questions that were also used for tuning, so
Phase 10 repeats them on real manuals with new questions and a real LLM.

| Gate | Result |
|---|---|
| Loader | Compared; PyMuPDF chosen in Phase 10 (ADR 0014) |
| `PGVectorStore` on our own table, filters, hybrid search | Works; exact identifiers 21 of 22, and 22 of 22 in Phase 10. Not used (§9.2) |
| Access filters on both paths | Passed, no leaks |
| Indexing API | Works. Not used (§15.1) |
| Agent tool, caps, citations, abstention | Passed with a fake model |
| Import paths | Confirmed (§3.1) |
| Embedding provider | None: a local model since Phase 10 (ADR 0014) |

The gates were:

-   Loader choice (`PyMuPDF4LLMLoader` vs `DoclingLoader`) on real manuals,
    including tables and any scanned pages.
-   `PGVectorStore` with an Alembic-managed table, metadata columns,
    filter operators, and `HybridSearchConfig`. Exact error codes and part
    numbers must be found by the hybrid search.
-   Access filters (organization, role, document ACL, lifecycle status)
    hold on both the vector path and the keyword path.
-   Whether the indexing API and a `RecordManager` work with
    `PGVectorStore` (otherwise use deterministic chunk IDs).
-   The agent retrieval tool (§10.6): `content_and_artifact` response,
    search caps through the middleware, evidence IDs, citation validation,
    and abstention when nothing is found.
-   Package and import paths for retriever and reranker helpers
    (`ContextualCompressionRetriever`, `CrossEncoderReranker`,
    `ParentDocumentRetriever`), some of which live in `langchain-classic`.
-   Embedding provider choice and data-handling terms, since chunk text is
    sent to it.
-   Optional later: `ParentDocumentRetriever` for small-to-big retrieval,
    and semantic chunking, only if evaluation shows a need.

## 23. Summary

FieldOps AI's RAG system should be a controlled knowledge pipeline and
retrieval service, not a loose collection of embeddings. Documents are
registered, validated, extracted, normalized, enriched, chunked,
embedded, evaluated, and published as versioned knowledge. Retrieval
uses trusted metadata filters, lexical and vector search, optional
reranking, and evidence assembly.

The AI receives only authorized, relevant evidence with source
provenance. It uses that evidence to reason, but business policy and
operational decisions remain in the backend. This provides technical
grounding while maintaining access control, revision awareness,
auditability, and recoverable ingestion.
