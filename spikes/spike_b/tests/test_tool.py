"""Item 7: content_and_artifact, evidence IDs, citation validation, abstention, argument validation."""

import json

import pytest
from langchain_core.messages import ToolCall, ToolMessage
from pydantic import ValidationError

from spike.tool import TOOL_NAME, EvidenceRegistry, make_search_tool
from tests.conftest import corpus_ids


def call(tool, **args) -> ToolMessage:
    return tool.invoke(ToolCall(name=TOOL_NAME, args=args, id="call-1", type="tool_call"))


def test_content_and_artifact(service, scope_a):
    reg = EvidenceRegistry()
    tool = make_search_tool(service, scope_a, reg)
    msg = call(tool, query="pump filter 06R018-027")
    assert isinstance(msg, ToolMessage)
    payload = json.loads(msg.content)
    assert payload["results"] and len(payload["results"]) <= 5
    assert msg.artifact and all(hasattr(d, "page_content") for d in msg.artifact)  # raw Documents
    ids = [r["evidence_id"] for r in payload["results"]]
    assert set(ids) <= set(reg.items) and len(ids) == len(msg.artifact)
    # the model sees bounded excerpts and source fields, never embeddings or internal ids
    for r in payload["results"]:
        assert set(r) == {"evidence_id", "title", "revision", "section", "pages", "applies_to", "excerpt"}
        assert len(r["excerpt"]) <= 703
    assert set(payload) == {"note", "results"}  # no embeddings, scores, filters or internal ids


def test_evidence_ids_are_per_run(service, scope_a):
    r1, r2 = EvidenceRegistry(), EvidenceRegistry()
    m1 = call(make_search_tool(service, scope_a, r1), query="MS35058-22")
    call(make_search_tool(service, scope_a, r2), query="MS35058-22")
    ids1 = [r["evidence_id"] for r in json.loads(m1.content)["results"]]
    assert ids1 and not set(ids1) & set(r2.items)
    valid, invalid = r2.validate_citations(f"See [{ids1[0]}].")
    assert valid == [] and invalid == [ids1[0]]


@pytest.mark.parametrize("text,ok", [
    ("The pump is blocked [{id}].", True),
    ("Blocked motor [{id}] and [ev-00000000].", False),
    ("Made up [ev-zzzz].", False),
    ("Malformed [ev-].", False),
])
def test_citation_validation(service, scope_a, text, ok):
    reg = EvidenceRegistry()
    msg = call(make_search_tool(service, scope_a, reg), query="circulator pump error E1 blocked motor")
    eid = json.loads(msg.content)["results"][0]["evidence_id"]
    valid, invalid = reg.validate_citations(text.format(id=eid))
    assert (not invalid) is ok
    if ok:
        assert valid == [eid]


def test_abstention_is_explicit(service, scope_a):
    reg = EvidenceRegistry()
    msg = call(make_search_tool(service, scope_a, reg), query="torque for diesel generator cylinder head bolts")
    assert json.loads(msg.content) == {"results": [], "note": "no relevant approved knowledge found"}
    assert msg.artifact == [] and reg.items == {}


@pytest.mark.parametrize("args", [
    {"query": "E1", "organization_id": "bbbbbbbb-0000-0000-0000-000000000002"},
    {"query": "E1", "filter": {"status": "draft"}},
    {"query": "E1", "limit": 50},
    {"query": "E1", "doc_type": "all"},
    {"query": "x" * 301},
    {"query": ""},
])
def test_bad_arguments_are_rejected(service, scope_a, args):
    tool = make_search_tool(service, scope_a, EvidenceRegistry())
    with pytest.raises(ValidationError):
        tool.invoke(args)


def test_tool_schema_has_no_scope_fields(service, scope_a):
    tool = make_search_tool(service, scope_a, EvidenceRegistry())
    props = tool.tool_call_schema.model_json_schema()["properties"]
    assert set(props) == {"query", "doc_type", "limit"}


def test_doc_type_filter(service, scope_a):
    docs = service.search(scope_a, "pump", doc_type="parts", mode="vector")
    assert docs == []  # the fixture corpus has only doc_type=manual
    assert corpus_ids(service.search(scope_a, "pump filter", doc_type="manual", mode="vector"))


def test_unknown_identifier_is_flagged(service, scope_a):
    msg = call(make_search_tool(service, scope_a, EvidenceRegistry()), query="circulator pump stops with error E99")
    payload = json.loads(msg.content)
    assert payload["identifiers_not_found"] == ["E99"] and "warning" in payload
    ok = json.loads(call(make_search_tool(service, scope_a, EvidenceRegistry()), query="circulator pump error E1").content)
    assert "identifiers_not_found" not in ok


def test_another_organizations_identifier_looks_unknown(service, scope_a):
    """The warning must not reveal that the identifier exists in another organization."""
    r = service.search(scope_a, "pump error ZX-9000")
    assert r.missing_identifiers == ["ZX-9000"]
