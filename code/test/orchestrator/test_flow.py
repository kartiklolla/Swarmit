"""Section 7: review, dissolution, child swarm, consistency, audit coverage. The P2 acceptance gate."""
import os
import sys
from typing import get_args

import pytest

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import DEMO1, DEMO4  # noqa: E402
from p2_fakes import audit, gateway, host, make_orch, market, world  # noqa: E402,F401 - fixtures

from swarm.contracts import AUDIT_COVERAGE, EventType
from swarm.orchestrator.swarm import ReviewError

P2_EVENTS = list(get_args(EventType))[:19]   # first block of EventType = Part 2 events (PLAN §10.4)


async def _in_review(orch, text=DEMO1):
    inv = await orch.investigate(text, requester="analyst")
    assert (await orch.wait(inv)).value == "IN_REVIEW", orch.get(inv)["error"]
    return inv


async def test_done_demo1_flow_reaches_dissolved(make_orch, audit, gateway, market):
    orch = make_orch()
    inv = await _in_review(orch)
    await orch.review(inv, "approve", by="reviewer", note="agree with findings")
    assert orch.get(inv)["state"] == "DISSOLVED"
    assert gateway.revoked == [inv]
    assert market.settled and market.settled[0][0] == inv
    dissolved = audit.of(inv, "swarm_dissolved")[0].payload
    assert dissolved["grants_left"] == 0 and dissolved["verdict"] == "approve"
    assert orch.get(inv)["audit_verified"] is True        # verified after the last event, so it covers it
    review = audit.of(inv, "review_decision")[0].payload
    assert review["insight_hash"] == orch.get(inv)["insight_hash"]       # approval bound to the insight
    assert audit.verify(inv)


async def test_requester_cannot_approve_own_investigation(make_orch):
    orch = make_orch()
    inv = await _in_review(orch)
    with pytest.raises(ReviewError):
        await orch.review(inv, "approve", by="analyst", note="")
    with pytest.raises(ReviewError):
        await orch.review(inv, "maybe", by="reviewer", note="")
    assert orch.get(inv)["state"] == "IN_REVIEW"


async def test_reject_blames_first_wrong_node(make_orch, market):
    orch = make_orch()
    inv = await _in_review(orch)
    # H1 claim is derived from the transfer claim; both rejected -> only the transfer agent is blamed
    await orch.review(inv, "reject", by="reviewer", note="FD-3 log misread",
                      rejected_claims=["risk.analyze:1", "evidence.transfers.scan:1"])
    outcomes = market.settled[0][1]
    blamed = {o["capability"] for o in outcomes if o["blamed"]}
    assert blamed == {"evidence.transfers.scan"}
    assert next(o for o in outcomes if o["capability"] == "evidence.transfers.scan")["r"] == 0.0
    assert next(o for o in outcomes if o["capability"] == "risk.analyze")["r"] == 1.0
    assert orch.get(inv)["state"] == "DISSOLVED"


async def test_further_investigation_starts_linked_child_swarm(make_orch, audit):
    orch = make_orch()
    inv = await _in_review(orch)
    child = await orch.review(inv, "further", by="reviewer", note="also check PrintNest subcontracting")
    assert orch.get(inv)["state"] == "DISSOLVED" and orch.get(inv)["children"] == [child]
    assert audit.of(inv, "child_swarm_created")[0].payload["child_id"] == child
    await orch.wait(child)
    c = orch.get(child)
    assert c["parent_id"] == inv and orch.swarms[child].root_id == inv   # same PII token salt
    assert "subcontracting" in c["spec"]["requested_outputs"]


async def test_grants_left_after_revoke_halts(make_orch, gateway):
    gateway.grants_left_after_revoke = 1
    orch = make_orch()
    inv = await _in_review(orch)
    await orch.review(inv, "approve", by="reviewer", note="")
    assert orch.get(inv)["state"] == "HALTED"


async def test_same_objective_twice_gives_same_swarm_and_decision_hash(make_orch, audit):
    orch = make_orch()
    a = await _in_review(orch)
    await orch.review(a, "approve", by="reviewer", note="")
    b = await _in_review(orch)
    assert orch.get(a)["decision_hash"] == orch.get(b)["decision_hash"]
    assert audit.of(b, "plan_proposed")[0].payload["source"] == "cache"


async def test_decision_hash_differs_for_a_different_question(make_orch):
    orch = make_orch()
    a, b = await _in_review(orch), await _in_review(orch, DEMO4)
    assert orch.get(a)["decision_hash"] != orch.get(b)["decision_hash"]


async def test_every_p2_event_type_is_emitted(make_orch, audit):
    assert P2_EVENTS[0] == "investigation_created" and P2_EVENTS[-1] == "swarm_dissolved"
    orch = make_orch()
    inv = await _in_review(orch)
    await orch.review(inv, "further", by="reviewer", note="more")
    emitted = set(audit.types(inv))
    assert set(P2_EVENTS) <= emitted, set(P2_EVENTS) - emitted
    # every audit requirement that P2 can prove is proven in this run
    for requirement, events in AUDIT_COVERAGE.items():
        mine = [e for e in events if e in P2_EVENTS]
        assert not mine or set(mine) & emitted, requirement


async def test_pii_never_reaches_the_audit_log(make_orch, audit):
    orch = make_orch()
    orch.deps.tokenize = lambda text, root: text.replace("Jane Roe", "<PERSON_1a2b3c4d>")
    inv = await _in_review(orch, DEMO1 + " Customer Jane Roe complained.")
    assert "Jane Roe" not in str([e.payload for e in audit.of(inv)])
    assert orch.get(inv)["spec"]["entity_ids"] == ["V-07"]


@pytest.mark.parametrize("llm", [None, "nollm"])
async def test_full_flow_works_offline_without_any_llm(make_orch, audit, llm):
    from swarm.orchestrator.llm import NoLLM
    orch = make_orch(llm=NoLLM() if llm == "nollm" else None)
    inv = await _in_review(orch)
    assert audit.of(inv, "plan_proposed")[0].payload["source"] == "fallback"
    await orch.review(inv, "approve", by="reviewer", note="")
    assert orch.get(inv)["state"] == "DISSOLVED"
