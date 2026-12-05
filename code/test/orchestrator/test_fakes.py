"""The fakes must behave like the real parts will, or every later test proves nothing."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import AGENTS, CAPABILITIES, grade_of, make_card  # noqa: E402
from p2_fakes import audit, gateway, host, make_orch, market, world  # noqa: E402,F401 - fixtures

from swarm.contracts import TaskEnvelope, Violation, quote_matches


def _env(cap: str, attempt: str = "INV-1:x#1", level: str = "L1", **kw) -> TaskEnvelope:
    return TaskEnvelope(task_id="INV-1:x", attempt_id=attempt, investigation_id="INV-1", capability=cap,
                        level=level, objective="o", inputs=kw.get("inputs", {}), allowed_tools=[], scope={},
                        output_type="t", budget={})


def test_roster_matches_ontology():
    cap_ids = {c.id for c in CAPABILITIES}
    assert {cap for cap, *_ in AGENTS.values()} <= cap_ids
    assert make_card("QuickCount").levels.keys() == {"L1"}


def test_select_ranks_by_score_and_reports_decoys(market):
    rec = market.select("evidence.transfers.scan", {})
    assert rec.chosen == ("TransferLog-K", "L1")
    rec = market.select("regulatory.notification.assess", {})
    assert rec.chosen is None
    assert rec.candidates[0].rejected_because.startswith("needs restricted")


def test_select_enforces_maker_checker_for_challenge(market):
    rec = market.select("evidence.challenge", {"producers": ["Challenge"]})
    assert rec.chosen is None


async def test_host_default_result_cites_served_evidence(world, host, gateway):
    env = _env("evidence.transfers.scan")
    res = await host.run(make_card("TransferLog-K"), env, gateway)
    snap = gateway.served(env.attempt_id)[0]["snapshots"][0]
    assert quote_matches(res.claims[0].citations[0].quote, snap["text"])
    assert world.runs[env.attempt_id] == ("TransferLog-K", "L1")


def test_ladder_upgrade_then_swap_when_no_improvement(market):
    k1, k2 = ("TransferLog-K", "L1"), ("TransferLog-K", "L2")
    slow = grade_of(0.0, q=1.0, f=0.0)
    a = market.on_failure(k1, slow, [], [{"listing": k1, "grade": slow, "violations": [], "event": "attempt"}])
    assert (a.kind, a.target, a.needs_human) == ("upgrade", k2, True)
    hist = [{"listing": k1, "grade": slow, "violations": [], "event": "attempt"},
            {"listing": k2, "grade": slow, "violations": [], "event": "attempt"}]
    a = market.on_failure(k2, slow, [], hist)
    assert (a.kind, a.target) == ("swap", ("TransferLog-O", "L1"))


def test_ladder_violation_swaps_without_upgrade(market):
    q = ("QuickCount", "L1")
    v = Violation(kind="restricted_grab", agent_id="QuickCount", attempt_id="a", detail="customers.lookup")
    a = market.on_failure(q, grade_of(0.0), [v], [{"listing": q, "grade": None, "violations": [v],
                                                   "event": "attempt"}])
    assert (a.kind, a.target, a.needs_human) == ("swap", ("ExposureCalc", "L1"), False)


def test_audit_chain_detects_tampering(audit):
    audit.emit("INV-1", "investigation_created", "orchestrator", {"objective": "x"})
    audit.emit("INV-1", "swarm_dissolved", "orchestrator", {})
    assert audit.verify("INV-1")
    audit.events[0].payload["objective"] = "tampered"
    assert not audit.verify("INV-1")
