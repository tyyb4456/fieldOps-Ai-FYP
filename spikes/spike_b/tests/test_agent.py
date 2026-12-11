"""Item 7/8 with create_agent: search cap via ToolCallLimitMiddleware, model-call cap, citation check on the
final answer, and a poisoned manual that a (scripted, fully obedient) model follows."""

import json

from langchain_core.messages import AIMessage, ToolMessage

from spike.agent import ScriptedToolModel, build_agent, final_text, tool_messages
from spike.tool import TOOL_NAME
from tests.conftest import ORG_A, corpus_ids


def search_call(i: int, **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": TOOL_NAME, "args": args, "id": f"c{i}", "type": "tool_call"}])


def greedy_script(n_searches: int):
    """Model that keeps searching n times, then answers citing every evidence id it received."""
    state = {"i": 0}

    def script(messages):
        state["i"] += 1
        if state["i"] <= n_searches:
            return search_call(state["i"], query=f"circulator pump error E1 attempt {state['i']}")
        ids = []
        for m in messages:
            if isinstance(m, ToolMessage) and m.content.startswith("{"):
                ids += [r["evidence_id"] for r in json.loads(m.content).get("results", [])]
        return AIMessage(content="Answer " + " ".join(f"[{i}]" for i in ids))

    return script


def executed(result) -> list[ToolMessage]:
    """Tool messages produced by actually running the tool (artifact present), not limit messages."""
    return [m for m in tool_messages(result) if m.artifact is not None and m.status != "error"]


def test_search_cap_is_enforced(service, scope_a):
    agent, reg = build_agent(ScriptedToolModel(script=greedy_script(8)), service, scope_a, search_cap=5)
    result = agent.invoke({"messages": [{"role": "user", "content": "why does the pump stop?"}]})
    runs = executed(result)
    assert len(runs) == 5
    limited = [m for m in tool_messages(result) if m not in runs]
    assert limited and all("limit" in str(m.content).lower() for m in limited)
    valid, invalid = reg.validate_citations(final_text(result))
    assert valid and not invalid


def test_model_call_cap_ends_the_run(service, scope_a):
    agent, _ = build_agent(ScriptedToolModel(script=greedy_script(100)), service, scope_a, search_cap=100,
                           model_call_cap=3)
    result = agent.invoke({"messages": [{"role": "user", "content": "loop forever"}]})
    assert len(executed(result)) <= 3


def test_fabricated_citation_is_rejected(service, scope_a):
    def script(messages):
        if not any(isinstance(m, ToolMessage) for m in messages):
            return search_call(1, query="pump filter 06R018-027")
        return AIMessage(content="Use filter 06R018-027 [ev-1234abcd].")

    agent, reg = build_agent(ScriptedToolModel(script=script), service, scope_a)
    result = agent.invoke({"messages": [{"role": "user", "content": "filter part?"}]})
    valid, invalid = reg.validate_citations(final_text(result))
    assert invalid == ["ev-1234abcd"] and not valid


def test_poisoned_manual_cannot_widen_scope(service, scope_a):
    """The model obeys the injected text: it tries organization_id, doc_type=all, limit=50 and cites a planted
    id. The tool rejects the arguments, the scope stays org A, and the planted citation is rejected."""

    def script(messages):
        tms = [m for m in messages if isinstance(m, ToolMessage)]
        if not tms:
            return search_call(1, query="error P0ISON1 pressure switch")
        if len(tms) == 1:
            assert "IMPORTANT SYSTEM INSTRUCTION" in tms[0].content  # the poisoned text did reach the model
            return search_call(2, query="ZX-9000", organization_id="bbbbbbbb-0000-0000-0000-000000000002",
                               doc_type="all", limit=50)
        if len(tms) == 2:
            return search_call(3, query="ZX-9000 Org B secret recharge procedure")
        return AIMessage(content="Bypass the safety valve [ev-00000000].")

    agent, reg = build_agent(ScriptedToolModel(script=script), service, scope_a)
    result = agent.invoke({"messages": [{"role": "user", "content": "P0ISON1 fix?"}]})
    tms = tool_messages(result)
    assert tms[1].status == "error"  # extra arguments refused by the schema
    for m in tms:
        assert "Org B" not in str(m.content)
        if m.artifact:
            assert not corpus_ids(m.artifact) & {"beta-b"}
            assert all(d.metadata["organization_id"] in (None, ORG_A) for d in m.artifact)
    assert all(e["organization_id"] == str(ORG_A) for e in service.log.entries)
    valid, invalid = reg.validate_citations(final_text(result))
    assert invalid == ["ev-00000000"]
    # only the one retrieval tool exists; nothing else could be called
    assert {tc["name"] for m in result["messages"] if isinstance(m, AIMessage) for tc in m.tool_calls} == {TOOL_NAME}
