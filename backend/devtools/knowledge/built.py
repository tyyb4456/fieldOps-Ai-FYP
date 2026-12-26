"""Asks the search of the app itself: ``KnowledgeSearch`` with PostgreSQL, neighbouring pieces, cut
excerpts and the order for the equipment of a job. ``measure.py`` compared models without them.

    uv run python -m devtools.knowledge.built [--misses] [--by-model | --second] [--no-reranker]

Runs on this machine only, in a database that it makes for this and deletes. The pieces and their
vectors are those of ``measure.py``; only the questions are embedded. Three tables: the questions of
Part A, to compare with it; the fresh ones without a job; and those again with the equipment of the
manual that has the answer.

``--by-model``: only the Urdu questions, with the English searches that a model has written for them
(``devtools.evaluate_documents --run --queries``).
``--second``: only the questions for the limit of 0.69.
"""

import json
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from alembic import command
from sqlalchemy import insert, update
from sqlalchemy.orm import Session

from app.application.knowledge.prepare import context_line
from app.application.knowledge.retrieval import (
    Applies,
    SearchRequest,
    SearchResult,
    SearchScope,
)
from app.application.knowledge.search import KnowledgeSearch
from app.config import Settings
from app.domain.knowledge.documents import Audience, DocType, JobKind, JobStatus, VersionStatus
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import (
    IngestionJob,
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeDocumentModel,
    KnowledgeDocVersion,
    Organization,
    User,
)
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.knowledge.embedding import BGE_SMALL_EN
from app.infrastructure.knowledge.rerankers import LocalReranker
from devtools.knowledge.load import LOCAL, MANUALS
from devtools.knowledge.measure import QUESTIONS, Entry, Vectors, corpus, plain
from devtools.knowledge.targets import FRESH_TARGETS, SECOND_TARGETS, TARGETS, Target
from tests.integration.databases import alembic_config, temporary_database

FRESH = MANUALS.with_name("fresh_questions.json")
SECOND = MANUALS.with_name("second_questions.json")
BY_MODEL = MANUALS.with_name("searched_by_a_model.json")
SIZE = 1500
ORGANIZATIONS = ("A", "B")

Question = Mapping[str, Any]
Ask = Callable[[Question, str, str | None], SearchResult]


@dataclass(frozen=True, slots=True, kw_only=True)
class Found:
    question: Question
    # Of the first result with the answer, or 0.
    place: int
    empty: bool
    warned: bool
    # The titles of manuals that belong to the other organization only.
    foreign: int
    # Results that say something wrong about the equipment of the job.
    wrong_labels: int


def place_of(question: Question, result: SearchResult, titles: Mapping[str, str]) -> int:
    for place, one in enumerate(result.results, 1):
        text = plain(one.excerpt)
        if any(
            titles[a["manual"]] == one.document_title and any(plain(k) in text for k in a["keys"])
            for a in question.get("answers", ())
        ):
            return place
    return 0


def look(
    question: Question, result: SearchResult, manuals: Sequence[Mapping[str, Any]], job: str | None
) -> Found:
    titles = {m["id"]: m["title"] for m in manuals}
    of_title = {m["title"]: m for m in manuals}
    wrong = foreign = 0
    for one in result.results:
        manual = of_title[one.document_title]
        foreign += not manual["public"] and manual["org"] != question["org"]
        right = (
            None
            if job is None
            else Applies.ALL_EQUIPMENT
            if not manual["models"]
            else Applies.THIS_EQUIPMENT
            if manual["id"] == job
            else Applies.OTHER_EQUIPMENT
        )
        wrong += one.applies is not right
    return Found(
        question=question,
        place=place_of(question, result, titles),
        empty=not result.results,
        warned=bool(result.identifiers_not_found),
        foreign=foreign,
        wrong_labels=wrong,
    )


def _share(values: Iterable[bool]) -> float:
    listed = list(values)
    return sum(listed) / len(listed) if listed else 0.0


def fresh_numbers(rows: Sequence[Found], searched_as: Sequence[Found]) -> dict[str, float]:
    def of(name: str) -> list[Found]:
        return [r for r in rows if r.question["set"] == name]

    english = [r for r in of("fresh") if "answers" in r.question]
    nothing = [r for r in of("fresh") if r.question["kind"] == "no_answer"]
    # Each question exists in Urdu and in Roman Urdu, with the same English search.
    once = [r for r in searched_as if r.question["set"] == "urdu"]
    everything = [*rows, *searched_as]
    return {
        "exact": _share(r.place > 0 for r in english if "exact" in r.question),
        "ordinary": _share(r.place > 0 for r in english if "exact" not in r.question),
        "mrr": sum(1 / r.place for r in english if r.place) / max(len(english), 1),
        "searched_as": _share(r.place > 0 for r in once),
        "no_answer": _share(r.empty or r.warned for r in nothing),
        "wrongly_empty": _share(r.empty for r in english),
        "other_model_found": _share(r.place > 0 for r in of("other_model")),
        "wrong_labels": float(sum(r.wrong_labels for r in everything)),
        "other_organization": float(sum(r.foreign for r in everything)),
        "urdu": _share(r.place > 0 for r in of("urdu")),
        "roman_urdu": _share(r.place > 0 for r in of("roman_urdu")),
    }


def second_numbers(rows: Sequence[Found]) -> dict[str, float]:
    answered = [r for r in rows if "answers" in r.question]
    return {
        "ordinary": _share(r.place > 0 for r in answered),
        "no_answer": _share(r.empty or r.warned for r in rows if "answers" not in r.question),
        "wrongly_empty": _share(r.empty for r in answered),
        "other_organization": float(sum(r.foreign for r in rows)),
    }


def part_a_numbers(rows: Sequence[Found], searched_as: Sequence[Found]) -> dict[str, float]:
    """The same arithmetic as ``measure.numbers``, with what the app gives back."""
    result: dict[str, float] = {}
    english: list[Found] = []
    for name in ("old", "new"):
        own = [r for r in rows if r.question["set"] == name and "answers" in r.question]
        english += own
        result[f"exact_{name}"] = _share(r.place > 0 for r in own if "exact" in r.question)
        result[f"recall_{name}"] = _share(r.place > 0 for r in own)
        result[f"mrr_{name}"] = sum(1 / r.place for r in own if r.place) / max(len(own), 1)
    for name in ("urdu", "roman_urdu"):
        result[f"recall_{name}"] = _share(r.place > 0 for r in rows if r.question["set"] == name)
    nothing = [r for r in rows if r.question["kind"] == "no_answer"]
    return result | {
        "recall_searched_as": _share(r.place > 0 for r in searched_as),
        "no_answer": _share(r.empty or r.warned for r in nothing),
        "wrongly_empty": _share(r.empty for r in english),
        "other_organization": float(sum(r.foreign for r in [*rows, *searched_as])),
    }


def _publish(
    session: Session,
    organization_id: UUID,
    user_id: UUID,
    manual: Mapping[str, Any],
    entries: Sequence[Entry],
    vectors: Any,
) -> None:
    now = datetime.now(UTC)
    document = KnowledgeDocument(
        organization_id=organization_id,
        title=manual["title"],
        doc_type=DocType(manual["kind"]),
        audience=Audience.TECHNICAL,
        language="en",
    )
    session.add(document)
    session.flush()
    session.add_all(
        KnowledgeDocumentModel(
            organization_id=organization_id,
            document_id=document.id,
            manufacturer=manual["id"],
            model=model,
        )
        for model in manual["models"]
    )
    version = KnowledgeDocVersion(
        organization_id=organization_id,
        document_id=document.id,
        number=1,
        status=VersionStatus.CHECKED,
        file_name="manual.pdf",
        storage_key=str(uuid4()),
        checksum_sha256=manual["sha256"],
        size_bytes=1,
        page_count=max(e.piece.page_end for e in entries),
        uploaded_by_user_id=user_id,
        checked_at=now,
    )
    session.add(version)
    session.flush()
    job = IngestionJob(
        organization_id=organization_id,
        document_version_id=version.id,
        kind=JobKind.PREPARE,
        status=JobStatus.PROCESSING,
        stage="embedding",
    )
    session.add(job)
    session.flush()
    session.execute(
        insert(KnowledgeChunk),
        [
            {
                "organization_id": organization_id,
                "document_version_id": version.id,
                "ingestion_job_id": job.id,
                "position": e.piece.position,
                "text": e.piece.text,
                "context": context_line(e.piece, title=manual["title"], models=manual["models"]),
                "section": e.piece.section,
                "page_start": e.piece.page_start,
                "page_end": e.piece.page_end,
                "kind": e.piece.kind,
                "content_hash": e.key,
                "embedding_model": BGE_SMALL_EN.name,
                "embedding": vector.tolist(),
            }
            for e, vector in zip(entries, vectors.matrix(entries), strict=True)
        ],
    )
    job.status, job.ended_at = JobStatus.SUCCEEDED, now
    session.flush()
    session.execute(
        update(KnowledgeDocVersion)
        .where(KnowledgeDocVersion.id == version.id)
        .values(status=VersionStatus.PUBLISHED, index_job_id=job.id, published_at=now)
    )


def _load(session: Session, manuals: Sequence[Mapping[str, Any]], vectors: Any) -> dict[str, UUID]:
    """Manuals of the government are in both organizations, as in Part A."""
    entries = corpus(SIZE)
    user = User(clerk_user_id=uuid4().hex, email="measure@example.com", display_name="Measure")
    owners = {name: Organization(name=name) for name in ORGANIZATIONS}
    session.add_all([user, *owners.values()])
    session.flush()
    for name, organization in owners.items():
        for manual in manuals:
            if manual["public"] or manual["org"] == name:
                own = [e for e in entries if e.manual == manual["id"]]
                _publish(session, organization.id, user.id, manual, own, vectors)
    return {name: organization.id for name, organization in owners.items()}


def _ask_all(
    ask: Ask,
    questions: Sequence[Question],
    manuals: Sequence[Mapping[str, Any]],
    *,
    field: str = "text",
    own_equipment: bool = False,
) -> list[Found]:
    with_models = {m["id"] for m in manuals if m["models"]}

    def one(q: Question) -> Found:
        job = q.get("job")
        if own_equipment and job is None and "answers" in q:
            own = q["answers"][0]["manual"]
            job = own if own in with_models else None
        return look(q, ask(q, q[field], job), manuals, job)

    # Two at a time, as the machine has two cores.
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(one, [q for q in questions if field in q]))


def _show(
    title: str, targets: Sequence[Target], measured: Mapping[str, float], rows: Sequence[Found]
) -> None:
    print(f"\n{title}")
    for target in targets:
        value = measured[target.name]
        verdict = (
            "ok" if target.met(value) else "below the goal" if target.only_a_goal else "MISSED"
        )
        print(f"  {target.name:20} {value:6.3f}  {verdict}")
    for r in rows:
        q = r.question
        wrong = not r.place if "answers" in q else not (r.empty or r.warned)
        if wrong and q["kind"] != "foreign":
            print(f"    {q['id']} {q['kind']:12} {ascii(q.get('searched_as', q['text']))[:90]}")


def _by_model(
    ask: Ask, fresh: Sequence[Question], manuals: Sequence[Mapping[str, Any]], shown: bool
) -> None:
    written = json.loads(BY_MODEL.read_text(encoding="utf-8"))
    print("\nSearches that a model has written")
    for name in ("urdu", "roman_urdu"):
        own = [q for q in fresh if q["set"] == name and q["id"] in written]
        # Without a search nothing is found.
        asked = [{**q, "written": written[q["id"]]} for q in own if written[q["id"]]]
        rows = _ask_all(ask, asked, manuals, field="written")
        print(f"  {name}: {sum(r.place > 0 for r in rows)} of {len(own)} found")
        for r in rows if shown else ():
            if not r.place:
                print(f"    {r.question['id']} {ascii(r.question['written'])[:90]}")


def main(arguments: Sequence[str]) -> None:
    manuals = json.loads(MANUALS.read_text(encoding="utf-8"))
    of_part_a = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    fresh = json.loads(FRESH.read_text(encoding="utf-8"))
    vectors = Vectors(BGE_SMALL_EN.name)
    models = {m["id"]: (m["id"], m["models"][0]) for m in manuals if m["models"]}
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        engine = build_engine(Settings(database_url=url, _env_file=None))
        try:
            factory = build_session_factory(engine)
            started = time.perf_counter()
            with factory.begin() as session:
                organizations = _load(session, manuals, vectors)
            print(f"loaded in {time.perf_counter() - started:.0f} s", flush=True)
            service = KnowledgeSearch(
                unit_of_work_factory(factory),
                vectors.embedder,
                None if "--no-reranker" in arguments else LocalReranker(LOCAL / "models"),
            )

            def ask(question: Question, text: str, job: str | None) -> SearchResult:
                maker, model = models[job] if job is not None else (None, None)
                scope = SearchScope(
                    organization_id=organizations[question["org"]],
                    audience=Audience.TECHNICAL,
                    asset_manufacturer=maker,
                    asset_model=model,
                )
                return service.search(scope, SearchRequest(query=text))

            shown = "--misses" in arguments
            if "--by-model" in arguments:
                _by_model(ask, fresh, manuals, shown)
                return
            if "--second" in arguments:
                second = json.loads(SECOND.read_text(encoding="utf-8"))
                rows = _ask_all(ask, second, manuals)
                numbers = second_numbers(rows)
                _show("Second questions", SECOND_TARGETS, numbers, rows if shown else ())
                return
            started = time.perf_counter()
            for title, questions, targets, count, own in (
                ("Questions of Part A", of_part_a, TARGETS, part_a_numbers, False),
                ("Fresh questions", fresh, FRESH_TARGETS, fresh_numbers, False),
                ("Fresh, with the job's equipment", fresh, FRESH_TARGETS, fresh_numbers, True),
            ):
                rows = _ask_all(ask, questions, manuals, own_equipment=own)
                english = _ask_all(ask, questions, manuals, field="searched_as", own_equipment=own)
                asked = [r for r in rows if "searched_as" not in r.question]
                once = [r for r in english if r.question["set"] == "urdu"]
                _show(title, targets, count(rows, english), [*asked, *once] if shown else ())
                print(f"  after {time.perf_counter() - started:.0f} s", flush=True)
        finally:
            engine.dispose()


if __name__ == "__main__":
    main(sys.argv[1:])
