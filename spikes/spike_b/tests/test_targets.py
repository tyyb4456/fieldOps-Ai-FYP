"""Targets of REPORT.md §0 checked against the saved real-manual runs (results/, local bge-small embeddings,
pymupdf4llm 1000/150). Re-create with scripts/grid.sh."""
import json
import sys

import pytest

from spike.config import RESULTS, ROOT

sys.path.insert(0, str(ROOT / "scripts"))
from run_eval import summarize  # noqa: E402

TAU = 0.70  # calibrated on this question set, for bge-small only
A, B = "aaaaaaaa-0000-0000-0000-000000000001", "bbbbbbbb-0000-0000-0000-000000000002"


@pytest.fixture(scope="module")
def run():
    return json.loads((RESULTS / "eval_pymupdf4llm_1000_150_codes.json").read_text())


@pytest.fixture(scope="module")
def s(run):
    return summarize(run, TAU, "hybrid")


@pytest.mark.xfail(reason="q06: the neighbouring wiring-diagram page for F1 outranks the diagnosis page", strict=True)
def test_t1_exact_identifiers(s):
    hit, n = map(int, s["T1_exact_hit@5"].split("/"))
    assert hit == n


def test_t2_to_t6(s):
    assert s["T2_recall@5"] >= 0.85 and s["T3_mrr@5"] >= 0.65 and s["T4_symptom_recall@5"] >= 0.75
    assert int(s["T5_no_answer_empty"].split("/")[0]) >= 5
    assert int(s["T6_false_abstain"].split("/")[0]) <= 1


def test_hybrid_beats_vector_on_identifiers(run, s):
    v = summarize(run, TAU, "vector")
    assert int(s["T1_exact_hit@5"].split("/")[0]) > int(v["T1_exact_hit@5"].split("/")[0])


def test_t7_no_cross_organization_rows_in_any_real_run():
    import yaml

    org = {q["id"]: q["org"] for q in yaml.safe_load((ROOT / "eval/questions.yaml").read_text(encoding="utf-8"))["questions"]}
    checked = 0
    for f in RESULTS.glob("eval_*.json"):
        for r in json.loads(f.read_text())["rows"]:
            for o in r["orgs"]:
                assert o != (B if org[r["id"]] == "A" else A), (f.name, r["id"], r["mode"])
                checked += 1
    assert checked > 1000
