"""Compares piece sizes and embedding models with the questions, against ``targets.py``.

    uv run python -m devtools.knowledge.measure embed  [model] [size]
    uv run python -m devtools.knowledge.measure search [model] [size] [--misses]

Runs on this machine only: no network and no paid model. Vectors are kept in
``knowledge-local/vectors``, so ``embed`` can be stopped and goes on where it was. Words are
searched by PostgreSQL itself, in a temporary table of one connection: nothing stays in the
database.
"""

import hashlib
import json
import re
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import Connection, create_engine, text

from app.application.knowledge.documents import Page, Piece
from app.application.knowledge.identifiers import identifiers
from app.application.knowledge.prepare import context_line, embedded_text
from app.application.knowledge.ranking import Candidate, Hit, rank
from app.config import Settings
from app.infrastructure.knowledge.embedding import (
    BGE_SMALL_EN,
    MULTILINGUAL_E5_SMALL,
    OnnxEmbedder,
)
from app.infrastructure.knowledge.splitting import split
from devtools.knowledge.load import LOCAL, MANUALS
from devtools.knowledge.targets import TARGETS

MODELS = {m.name: m for m in (MULTILINGUAL_E5_SMALL, BGE_SMALL_EN)}
SIZES = {1000: 150, 1500: 200}
QUESTIONS = MANUALS.with_name("questions.json")
LIMIT = 5
CANDIDATES = 20
SAVE_EVERY = 64
# Below this, nothing is close enough. For bge-small it is the value of Spike B (ADR 0002), which
# was fixed before the new questions existed. The other one is the best for the old questions.
MIN_SIMILARITY = {BGE_SMALL_EN.name: 0.70, MULTILINGUAL_E5_SMALL.name: 0.85}


@dataclass(frozen=True, slots=True)
class Entry:
    manual: str
    organization: str
    # Manuals of the government are for every organization, as in Spike B.
    shared: bool
    piece: Piece
    text: str

    @property
    def key(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def corpus(size: int) -> list[Entry]:
    entries = []
    for manual in json.loads(MANUALS.read_text(encoding="utf-8")):
        loaded = json.loads((LOCAL / "pages" / f"{manual['id']}.json").read_text(encoding="utf-8"))
        pieces = split(
            [Page(p["number"], p["text"]) for p in loaded["pages"]],
            size=size,
            overlap=SIZES[size],
            parts_list=manual["kind"] == "parts",
        )
        entries += [
            Entry(
                manual["id"],
                manual["org"],
                manual["public"],
                piece,
                embedded_text(
                    context_line(piece, title=manual["title"], models=manual["models"]), piece.text
                ),
            )
            for piece in pieces
        ]
    return entries


class Vectors:
    """What was embedded before, by the text itself."""

    def __init__(self, model: str) -> None:
        self._model = MODELS[model]
        self._path = LOCAL / "vectors" / f"{model}.npz"
        self._path.parent.mkdir(exist_ok=True)
        self._known: dict[str, NDArray[np.float32]] = {}
        if self._path.exists():
            with np.load(self._path) as saved:
                self._known = dict(zip(saved["keys"].tolist(), saved["vectors"], strict=True))

    @cached_property
    def embedder(self) -> OnnxEmbedder:
        return OnnxEmbedder(self._model, LOCAL / "models" / self._model.name)

    def embed(self, entries: Sequence[Entry]) -> None:
        missing = sorted(
            {e.key: e.text for e in entries if e.key not in self._known}.items(),
            key=lambda item: len(item[1]),
        )
        started = time.perf_counter()
        for start in range(0, len(missing), SAVE_EVERY):
            batch = missing[start : start + SAVE_EVERY]
            vectors = self.embedder.embed_passages([t for _, t in batch])
            for (key, _), vector in zip(batch, vectors, strict=True):
                self._known[key] = np.array(vector, dtype=np.float32)
            self._save()
        seconds = time.perf_counter() - started
        print(f"{self._model.name}: {len(missing)} new in {seconds:.0f} s", flush=True)

    def matrix(self, entries: Iterable[Entry]) -> NDArray[np.float32]:
        return np.stack([self._known[e.key] for e in entries])

    def _save(self) -> None:
        new = self._path.with_suffix(".new.npz")
        np.savez(new, keys=list(self._known), vectors=np.stack(list(self._known.values())))
        new.replace(self._path)


class Words:
    """Exact matches by PostgreSQL. A slash separates: it reads "F1/LED1" as the name of a file."""

    def __init__(self, connection: Connection, entries: Sequence[Entry]) -> None:
        self._connection = connection
        connection.execute(
            text("CREATE TEMP TABLE piece (id int PRIMARY KEY, codes tsvector, words tsvector)")
        )
        connection.execute(
            text(
                "INSERT INTO piece"
                " VALUES (:id, to_tsvector('simple', translate(:content, '/', ' ')))"
            ),
            [{"id": i, "content": e.piece.text} for i, e in enumerate(entries)],
        )

    def containing(self, term: str) -> set[int]:
        found = self._connection.execute(
            text(
                "SELECT id FROM piece WHERE codes @@"
                " phraseto_tsquery('simple', translate(:term, '/', ' '))"
            ),
            {"term": term},
        )
        return set(found.scalars())


@dataclass(frozen=True, slots=True)
class Answer:
    hits: tuple[Hit, ...]
    best: float
    exact: bool
    missing: tuple[str, ...]


def search(
    query: str,
    visible: NDArray[np.bool_],
    entries: Sequence[Entry],
    matrix: NDArray[np.float32],
    vector: NDArray[np.float32],
    words: Words,
    min_similarity: float,
) -> Answer:
    similarity = np.where(visible, matrix @ vector, -1.0)
    found = {term: {i for i in words.containing(term) if visible[i]} for term in identifiers(query)}
    exact = set().union(*found.values())
    meaning = [int(i) for i in np.argsort(-similarity)[:CANDIDATES] if visible[i]]

    def candidate(i: int) -> Candidate:
        e = entries[i]
        return Candidate(
            document=e.manual,
            position=e.piece.position,
            section=e.piece.section,
            kind=e.piece.kind,
            similarity=float(similarity[i]),
            identifiers=sum(i in ids for ids in found.values()),
        )

    # Every exact match, so that ranking decides which are the best and not the database.
    chosen = [candidate(i) for i in dict.fromkeys([*exact, *meaning])]
    return Answer(
        rank(chosen, limit=LIMIT, min_similarity=min_similarity),
        float(similarity.max()),
        bool(exact),
        tuple(term for term, ids in found.items() if not ids),
    )


def _plain(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*_`|]|<br>", " ", value)).lower().strip()


def first_right(question: Mapping[str, Any], hits: Sequence[Hit], texts: Mapping[Any, str]) -> int:
    """The place of the first hit that contains the answer, or 0."""
    for place, hit in enumerate(hits, 1):
        content = _plain(" ".join(texts[(p.document, p.position)] for p in hit.pieces))
        if any(
            hit.best.document == a["manual"] and any(_plain(k) in content for k in a["keys"])
            for a in question["answers"]
        ):
            return place
    return 0


@dataclass(frozen=True, slots=True, kw_only=True)
class Row:
    question: Mapping[str, Any]
    place: int
    empty: bool
    warned: bool
    foreign: bool
    best: float


class Bench:
    def __init__(self, model: str, size: int, connection: Connection) -> None:
        self.entries = corpus(size)
        vectors = Vectors(model)
        self.matrix = vectors.matrix(self.entries)
        self.words = Words(connection, self.entries)
        self.texts = {(e.manual, e.piece.position): e.piece.text for e in self.entries}
        self.owner = {e.manual: e.organization for e in self.entries if not e.shared}
        self.visible = {
            org: np.array([e.shared or e.organization == org for e in self.entries])
            for org in ("A", "B")
        }
        self.questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
        asked = {q[k] for q in self.questions for k in ("text", "searched_as") if k in q}
        self.vectors = {
            t: np.array(vectors.embedder.embed_query(t), dtype=np.float32) for t in sorted(asked)
        }

    def run(self, min_similarity: float, *, field: str = "text") -> list[Row]:
        rows = []
        for q in self.questions:
            if field not in q:
                continue
            answer = search(
                q[field],
                self.visible[q["org"]],
                self.entries,
                self.matrix,
                self.vectors[q[field]],
                self.words,
                min_similarity,
            )
            rows.append(
                Row(
                    question=q,
                    place=first_right(q, answer.hits, self.texts) if "answers" in q else 0,
                    empty=not answer.hits,
                    warned=bool(answer.missing),
                    foreign=any(
                        self.owner.get(h.best.document, q["org"]) != q["org"] for h in answer.hits
                    ),
                    best=answer.best,
                )
            )
        return rows


def _share(values: Iterable[bool]) -> float:
    listed = list(values)
    return sum(listed) / len(listed) if listed else 0.0


def numbers(rows: Sequence[Row], searched_as: Sequence[Row]) -> dict[str, float]:
    def answerable(name: str) -> list[Row]:
        return [r for r in rows if r.question["set"] == name and "answers" in r.question]

    result = {}
    for name in ("old", "new"):
        chosen = answerable(name)
        result[f"exact_{name}"] = _share(r.place > 0 for r in chosen if "exact" in r.question)
        result[f"recall_{name}"] = _share(r.place > 0 for r in chosen)
        result[f"mrr_{name}"] = sum(1 / r.place for r in chosen if r.place) / len(chosen)
    english = answerable("old") + answerable("new")
    unanswerable = [r for r in rows if r.question["kind"] == "no_answer"]
    return result | {
        "recall_searched_as": _share(r.place > 0 for r in searched_as),
        "recall_urdu": _share(r.place > 0 for r in answerable("urdu")),
        "recall_roman_urdu": _share(r.place > 0 for r in answerable("roman_urdu")),
        "no_answer": _share(r.empty or r.warned for r in unanswerable),
        "wrongly_empty": _share(r.empty for r in english),
        "other_organization": float(sum(r.foreign for r in [*rows, *searched_as])),
    }


def _search(model: str, size: int, *, misses: bool) -> None:
    engine = create_engine(Settings().database_url.get_secret_value())
    least = MIN_SIMILARITY[model]
    with engine.connect() as connection:
        bench = Bench(model, size, connection)
        started = time.perf_counter()
        rows, searched_as = bench.run(least), bench.run(least, field="searched_as")
        each = (time.perf_counter() - started) / len([*rows, *searched_as]) * 1000
        connection.rollback()
    print(f"\n{model}, {size} characters, {len(bench.entries)} pieces, at least {least}")
    print(f"  {each:.0f} ms for a search, without the embedding of the question")
    _show(rows, searched_as, misses=misses)


def _show(rows: Sequence[Row], searched_as: Sequence[Row], *, misses: bool) -> None:
    measured = numbers(rows, searched_as)
    for target in TARGETS:
        value = measured[target.name]
        verdict = (
            "ok" if target.met(value) else "below the goal" if target.only_a_goal else "MISSED"
        )
        print(f"  {target.name:20} {value:6.3f}  {verdict}")
    if misses:
        for row in [*rows, *searched_as]:
            q = row.question
            wrong = not row.place if "answers" in q else not (row.empty or row.warned)
            if wrong and q["kind"] != "foreign":
                print(f"  {q['id']} {q['kind']:12} best {row.best:.2f} {ascii(q['text'])[:90]}")


def main(arguments: Sequence[str]) -> None:
    command = arguments[0]
    chosen = [a for a in arguments[1:] if a in MODELS] or list(MODELS)
    sizes = [int(a) for a in arguments[1:] if a.isdigit()] or list(SIZES)
    for model in chosen:
        for size in sizes:
            if command == "embed":
                Vectors(model).embed(corpus(size))
            else:
                _search(model, size, misses="--misses" in arguments)


if __name__ == "__main__":
    main(sys.argv[1:])
