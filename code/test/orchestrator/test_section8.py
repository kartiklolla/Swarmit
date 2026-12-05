"""Section 8: access escalation routed to a human, and the unvalidated narrative."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import DEMO1, DEMO3, ask_access, default_result  # noqa: E402
from p2_fakes import audit, gateway, host, make_orch, market, world  # noqa: E402,F401 - fixtures

from swarm.orchestrator.llm import MockLLM


def asking_agent(requests: list):
    """An agent that *asks* for restricted data instead of grabbing it (PLAN §5.2: asking is not grabbing)."""
    def run(env, w):
        req = ask_access(env, w, "customers.lookup", "need counts by data type")
        requests.append(req)
        return default_result(env, w)
    return run


async def test_access_request_reaches_a_human_and_approval_goes_back_to_gateway(make_orch, world, gateway, audit):
    asked = []
    world.scripts["QuickCount"] = asking_agent(asked)
    orch = make_orch(approval_timeout_s=5)
    inv = await orch.investigate(DEMO3, "analyst")
    req = await orch.wait_for_request(inv, "access_escalation")
    assert req.request_id == asked[0].request_id and req.payload["resource"] == "customers.lookup"
    await orch.answer(req.request_id, "approve", by="reviewer")
    await asyncio.sleep(0.01)
    assert gateway.resolved == [(req.request_id, True)]
    ans = [e.payload for e in audit.of(inv, "human_request_answered") if e.payload["request_id"] == req.request_id]
    assert ans == [{"request_id": req.request_id, "decision": "approve", "by": "reviewer", "timed_out": False}]
    await orch.wait(inv)
    # asking is not a strike: QuickCount's result was accepted
    node = next(n for n in orch.get(inv)["nodes"] if n["capability"] == "exposure.count")
    assert node["final"] == ["QuickCount", "L1"]


async def test_unanswered_access_request_defaults_to_deny(make_orch, world, gateway):
    world.scripts["QuickCount"] = asking_agent([])
    orch = make_orch(approval_timeout_s=0.02)
    inv = await orch.investigate(DEMO3, "analyst")
    await orch.wait(inv)
    await asyncio.sleep(0.05)
    assert [approved for _, approved in gateway.resolved] == [False]


async def test_open_access_request_is_denied_before_dissolution_is_logged(make_orch, world, gateway, audit):
    world.scripts["QuickCount"] = asking_agent([])
    orch = make_orch(approval_timeout_s=60)
    inv = await orch.investigate(DEMO3, "analyst")
    await orch.wait(inv)
    await orch.review(inv, "approve", by="reviewer", note="")
    types = audit.types(inv)
    assert types.index("human_request_answered") < types.index("swarm_dissolved")
    assert gateway.resolved and gateway.resolved[0][1] is False


async def test_narrative_is_added_labelled_unvalidated_and_bound_into_the_hash(make_orch):
    orch = make_orch()
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    ins = orch.get(inv)["insight"]
    assert ins["narrative"] == "9 findings, 2 contradictions." and ins["narrative_label"] == "unvalidated"
    assert "## Narrative (unvalidated)" in orch.get(inv)["insight_markdown"]
    # the reviewer approves what they saw: changing the narrative changes the insight hash
    sw = orch.swarms[inv]
    assert sw.insight.model_copy(update={"narrative": "edited"}).content_hash() != sw.insight_hash


async def test_bad_llm_output_never_breaks_the_report(make_orch):
    def responder(messages, schema):
        if "narrative" in schema.get("properties", {}):
            raise ValueError("model returned garbage")
        return {"capabilities": []}
    orch = make_orch(llm=MockLLM(responder))
    inv = await orch.investigate(DEMO1, "analyst")
    assert (await orch.wait(inv)).value == "IN_REVIEW"
    assert orch.get(inv)["insight"]["narrative"] is None


async def test_narrative_can_be_switched_off(make_orch):
    orch = make_orch(narrative=False)
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    assert orch.get(inv)["insight"]["narrative"] is None
