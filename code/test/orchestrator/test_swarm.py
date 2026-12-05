"""Section 4: the happy path. Demo 1 forms a swarm, runs it in dependency order, and reaches IN_REVIEW."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import DEMO1, DEMO4  # noqa: E402
from p2_fakes import audit, gateway, host, make_orch, market, world  # noqa: E402,F401 - fixtures


async def _run(make_orch, text, **cfg):
    orch = make_orch(**cfg)
    inv = await orch.investigate(text, requester="analyst")
    await orch.wait(inv)
    return orch, inv


def _delegations(audit, inv):
    return [e.payload for e in audit.of(inv, "task_delegated")]


async def test_demo1_reaches_in_review_with_expected_states(make_orch, audit):
    orch, inv = await _run(make_orch, DEMO1)
    view = orch.get(inv)
    assert view["state"] == "IN_REVIEW", view["error"]
    states = [(e.payload["from"], e.payload["to"]) for e in audit.of(inv, "swarm_state_changed")]
    assert states == [("FORMING", "ACTIVE"), ("ACTIVE", "CONSOLIDATING"), ("CONSOLIDATING", "IN_REVIEW")]
    assert [r["kind"] for r in view["open_requests"]] == ["final_review"]


async def test_ready_queue_respects_consumes(make_orch, audit):
    orch, inv = await _run(make_orch, DEMO1)
    order = [d["capability"] for d in _delegations(audit, inv)]
    pos = {c: i for i, c in enumerate(order)}
    for upstream in ("evidence.contract.review", "evidence.assessment.read", "risk.taxonomy.classify",
                     "third_party.fourth_party.assess"):
        assert pos[upstream] < pos["policy.check"]
    for upstream in ("policy.check", "kg.dependencies", "evidence.transfers.scan"):
        assert pos[upstream] < pos["risk.analyze"]
    assert order[-1] == "evidence.challenge"          # post-stage runs last


async def test_envelope_carries_scope_inputs_and_budget(make_orch, host):
    orch, inv = await _run(make_orch, DEMO1)
    env = {e.capability: e for e in host.envelopes}
    t = env["evidence.transfers.scan"]
    # P4's gateway reads scope.time_window as [start, end] ISO dates
    assert t.scope == {"entity_ids": ["V-07"], "time_window": ["2025-11-14", "2026-02-11"],
                       "root_investigation_id": inv}
    assert set(t.inputs) == {"entity_set", "time_window"} and t.budget["sla_ms"] == 1000
    assert t.task_id == f"{inv}:evidence.transfers.scan" and t.attempt_id.endswith("#1")
    ra = env["risk.analyze"]
    assert {"dependency_graph", "contract_findings", "transfer_findings", "assessment_findings",
            "policy_findings"} <= set(ra.inputs)
    assert len(ra.inputs["assessment_findings"]) == 2   # AssessmentReader + FourthParty


async def test_ineligible_only_listing_becomes_capability_gap(make_orch, audit):
    orch, inv = await _run(make_orch, DEMO1)
    gap = [e.payload for e in audit.of(inv, "capability_gap")]
    assert [g["capability"] for g in gap] == ["regulatory.notification.assess"]
    assert gap[0]["candidates"][0]["rejected_because"].startswith("needs restricted")   # "Why not LegalCounsel?"


async def test_runtime_recruitment_of_fourth_party(make_orch, audit, host):
    orch, inv = await _run(make_orch, DEMO1)
    need = audit.of(inv, "need_detected")[0].payload
    assert need == {"artifact_type": "vendor_ref", "capability": "third_party.fourth_party.assess",
                    "delegated_by": "ContractReader", "parent_task_id": f"{inv}:evidence.contract.review",
                    "depth": 1}
    fp = next(e for e in host.envelopes if e.capability == "third_party.fourth_party.assess")
    assert fp.parent_task_id == f"{inv}:evidence.contract.review" and fp.depth == 1
    assert fp.inputs["vendor_ref"][0]["name"] == "PrintNest"


async def test_depth_cap_blocks_recruitment(make_orch, audit):
    orch, inv = await _run(make_orch, DEMO1, max_depth=0)
    assert not audit.of(inv, "need_detected")
    assert any(g.payload.get("stage") == "recruit" for g in audit.of(inv, "capability_gap"))


async def test_different_objectives_form_different_swarms(make_orch):
    orch = make_orch()
    a = await orch.investigate(DEMO1, "analyst")
    b = await orch.investigate(DEMO4, "analyst")
    await orch.wait(a), await orch.wait(b)
    finals = lambda i: {n["capability"] for n in orch.get(i)["nodes"] if n["final"]}
    assert finals(b) == {"evidence.transfers.scan", "evidence.challenge"}
    assert len(finals(a)) == 9
