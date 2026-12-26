"""Measures a reranker behind the search by meaning (task 15; ADR 0014). The app does not use one.

    uv run python -m devtools.knowledge.reranked

A reranker reads the question and a piece together and gives one score. Here it orders the 20
pieces that are closest in meaning; pieces with a code of the question stay first. When no score
reaches the cut-off, there is no answer. The cut-off comes only from the questions of Part A. The
scores are kept in ``knowledge-local``, so a second run is quick. Nothing leaves this machine.
"""

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime
from sqlalchemy import create_engine
from tokenizers import Tokenizer, Truncation

from app.application.knowledge.ranking import Candidate, Hit, rank
from app.config import Settings
from app.infrastructure.knowledge.embedding import BGE_SMALL_EN
from devtools.knowledge import measure
from devtools.knowledge.load import LOCAL, MANUALS

NAME = "ms-marco-MiniLM-L6-v2"
FOLDER = LOCAL / "models" / NAME
SCORES = LOCAL / "vectors" / f"{NAME}-scores.json"
CANDIDATES = 20
MOST_TOKENS = 512
NEVER = -99.0


class Reranker:
    def __init__(self, folder: Path = FOLDER, kept: Path = SCORES) -> None:
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        tokenizer.truncation = Truncation(MOST_TOKENS, strategy="only_second")
        self._tokenizer = tokenizer.compile()
        self._session: Any = onnxruntime.InferenceSession(
            str(folder / "model.onnx"), providers=["CPUExecutionProvider"]
        )
        self._kept = kept
        self._scores: dict[str, float] = (
            json.loads(kept.read_text(encoding="utf-8")) if kept.exists() else {}
        )
        self.pairs, self.seconds = 0, 0.0

    def score(self, question: str, key: str, text: str) -> float:
        name = f"{question}|{key}"
        if name not in self._scores:
            started = time.perf_counter()
            pair = self._tokenizer.encode((question, text))
            given = {
                "input_ids": np.array([pair.ids], dtype=np.int64),
                "attention_mask": np.ones((1, len(pair.ids)), dtype=np.int64),
                "token_type_ids": np.array([pair.type_ids], dtype=np.int64),
            }
            self._scores[name] = float(self._session.run(None, given)[0][0][0])
            self.seconds += time.perf_counter() - started
            self.pairs += 1
        return self._scores[name]

    def save(self) -> None:
        self._kept.write_text(json.dumps(self._scores), encoding="utf-8")


Asked = tuple[Mapping[str, Any], str, list[Candidate], bool]


def _candidates(bench: measure.Bench, reranker: Reranker) -> list[Asked]:
    """The pieces for each question in English, with the score in place of the similarity."""
    keys = {(e.manual, e.piece.position): e.key for e in bench.entries}
    asked: list[Asked] = []
    for q in bench.questions:
        # The two scripts have the same English search.
        if q["set"] == "roman_urdu" and "searched_as" in q:
            continue
        text = q.get("searched_as", q["text"])
        got: list[Candidate] = []

        def keep(chosen: Sequence[Candidate], got: list[Candidate] = got, **_: Any) -> tuple[()]:
            got += chosen
            return ()

        original = vars(measure)["rank"]
        vars(measure)["rank"] = keep
        try:
            answer = measure.search(
                text,
                bench.visible[q["org"]],
                bench.entries,
                bench.matrix,
                bench.vectors[text],
                bench.words,
                0.0,
            )
        finally:
            vars(measure)["rank"] = original
        closest = sorted(got, key=lambda c: -c.similarity)[:CANDIDATES]
        chosen = [c for c in got if c.identifiers or c in closest]
        scored = []
        for c in chosen:
            place = (c.document, c.position)
            is_close = c in closest
            score = reranker.score(text, keys[place], bench.texts[place]) if is_close else NEVER
            scored.append(replace(c, similarity=score))
        asked.append((q, text, scored, bool(answer.missing)))
    return asked


def _numbers(
    bench: measure.Bench, asked: Sequence[Asked], cut_off: float
) -> tuple[dict[str, str], float]:
    def hits(one: Asked) -> tuple[Hit, ...]:
        return rank(one[2], limit=measure.LIMIT, min_similarity=cut_off)

    groups: dict[str, list[tuple[Asked, tuple[Hit, ...]]]] = {}
    for one in asked:
        q = one[0]
        name = (
            "no answer"
            if q["kind"] == "no_answer"
            else "exact"
            if "exact" in q
            else "from Urdu"
            if "searched_as" in q
            else "other model"
            if q["set"] == "other_model"
            else "ordinary"
        )
        if "answers" in q or name == "no answer":
            groups.setdefault(name, []).append((one, hits(one)))
    shown = {}
    empty = answered = 0
    for name, rows in sorted(groups.items()):
        if name == "no answer":
            good = sum(not h or one[3] for one, h in rows)
        else:
            good = sum(measure.first_right(one[0], h, bench.texts) > 0 for one, h in rows)
            if name in ("exact", "ordinary"):
                empty += sum(not h for _, h in rows)
                answered += len(rows)
        shown[name] = f"{good}/{len(rows)}"
    return shown | {"wrongly empty": f"{empty}/{answered}"}, empty / max(answered, 1)


def main() -> None:
    reranker = Reranker()
    engine = create_engine(Settings().database_url.get_secret_value())
    cut_off = None
    for name in ("questions.json", "fresh_questions.json", "second_questions.json"):
        measure.QUESTIONS = MANUALS.with_name(name)
        with engine.connect() as connection:
            bench = measure.Bench(BGE_SMALL_EN.name, 1500, connection)
            asked = _candidates(bench, reranker)
        reranker.save()
        print(f"\n{name}", flush=True)
        if cut_off is None:
            steps = [NEVER, *np.arange(-11.0, 4.1, 0.5).tolist()]
            numbers = {step: _numbers(bench, asked, step) for step in steps}
            for step, (shown, _) in numbers.items():
                print(f"  {step:6.1f} {shown}")
            # The highest one that hides at most 5% of the answers (the target of Part A).
            cut_off = max(step for step, (_, share) in numbers.items() if share <= 0.05)
            print(f"  cut-off: {cut_off}")
        print(f"  without a cut-off {_numbers(bench, asked, NEVER)[0]}")
        print(f"  with {cut_off:.1f}         {_numbers(bench, asked, cut_off)[0]}", flush=True)
    if reranker.pairs:
        print(f"\n{1000 * reranker.seconds / reranker.pairs:.0f} ms for one piece")


if __name__ == "__main__":
    main()
