"""GitHub issue #5 (from P2): the marketplace as the orchestrator calls it. Shapes copied from P2's swarm.py:
select ctx keys, Grade.violations, history entries with "event" (current attempt already appended), and
per-attempt settle outcomes. Only frozen-Protocol calls are used."""
import pytest

from swarm.contracts import Grade, Violation
from swarm.marketplace import MarketplaceGrade

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)

CR, TK, EX = "evidence.contract.review", "evidence.transfers.scan", "exposure.count"
TEXT = "Clause 14.2: Supplier may subcontract printing."


def g(q=1.0, f=1.0, reasons=()):
    return Grade(S=1, G=1, C=q, f=f, q=q, r=round(q * f, 6), reasons=list(reasons))


def ctx(**over):
    """P2's _ctx()."""
    return {"investigation_id": "INV-1", "min_level": "L1", "domain": "third_party_risk", "budget_left": 97,
            "exclude_agents": [], "producers": [], **over}


def attempt(listing, grade, violations=(), n=1, event="attempt"):
    return {"listing": listing, "grade": grade, "violations": list(violations), "event": event,
            "attempt_id": f"INV-1:cap#{n}"}


def decision(listing, grade, target, approved):
    return {"listing": listing, "grade": grade, "violations": [], "target": target,
            "event": "upgrade_approved" if approved else "upgrade_declined"}


def p2_passes(grade, violations):
    """P2's pass rule: no violations, q >= 0.7, f >= 1."""
    return grade is not None and not violations and grade.q >= 0.7 and grade.f >= 1.0


# ── 1. select ctx ──────────────────────────────────────────────────────────

def test_1_select_honours_p2_ctx_keys(market):
    assert market.select(CR, ctx(min_level="L2")).chosen == ("ContractReader", "L2")
    rec = market.select(CR, ctx(budget_left=0))
    assert rec.chosen is None
    assert "Costs 1, more than the 0 left in the budget." in rec.candidates[0].rejected_because
    assert market.select(TK, ctx(exclude_agents=["TransferLog-K"])).chosen == ("TransferLog-O", "L1")


def test_1_maker_checker_only_for_challenge(mk):
    from swarm.marketplace import MarketplaceService, Registry
    cards = [mk.card("challenge", "evidence.challenge", ["claims"], ["verdicts"]),
             mk.card("challenge-b", "evidence.challenge", ["claims"], ["verdicts"])]
    m = MarketplaceService(Registry(mk.caps, cards + mk.roster()[:1]))
    rec = m.select("evidence.challenge", ctx(producers=["challenge", "ContractReader"]))
    assert rec.chosen == ("challenge-b", "L1")
    [why] = [c.rejected_because for c in rec.candidates if (c.agent_id, c.level) == ("challenge", "L1")]
    assert why == "Made claims this check would review (maker-checker)."
    # a re-run of a non-checking task is not excluded by its own earlier claims
    assert m.select(CR, ctx(producers=["ContractReader"])).chosen == ("ContractReader", "L1")


def test_1_gap_and_short_why_not(market):
    rec = market.select("regulatory.notification.assess", ctx())
    assert rec.chosen is None
    assert rec.candidates[0].rejected_because == ("Needs restricted-privileged data; swarms are granted only "
                                                  "public, internal.")


# ── 2 + 3. grade: readable reasons, Grade.violations, P2's pass rule ──────

def test_2_reasons_are_sentences_and_served_is_p4_shape(market, mk):
    served = [{"tool": "contracts.get", "args": {"vendor_id": "V-07"}, "simulated_ms": 5722, "total_in_scope": 1,
               "snapshots": [{"evidence_id": "CT-1", "snapshot_hash": "h1", "text": TEXT}]}]
    res = mk.result([mk.claim("c1", "CT-1", TEXT, "may subcontract")], accounted=1)
    res.claims[0].citations[0].snapshot_hash = "h1"
    grade = market.grade(mk.envelope(sla_ms=2500), res, served)
    assert grade.reasons == ["Aborted at 2×SLA (5722 ms > 5000 ms)."]
    assert not p2_passes(grade, grade.violations)


def test_3_fabricated_citation_rides_on_grade_violations(market, mk):
    res = mk.result([mk.claim(f"c{i}", "E1", TEXT, TEXT) for i in range(3)] + [mk.claim("x", "E9", "f", "f")])
    grade = market.grade(mk.envelope(attempt_id="INV-1:cap#1"), res, [mk.snapshot("E1", TEXT, "INV-1:cap#1")])
    assert isinstance(grade, Grade) and isinstance(grade, MarketplaceGrade)
    assert grade.q == 0.75 and [v.kind for v in grade.violations] == ["fabricated_citation"]
    assert grade.model_dump()["violations"][0]["kind"] == "fabricated_citation"  # P2 stores model_dump()
    # P2: violations = gateway.violations + grade.violations -> fails its pass rule -> on_failure
    violations = list(grade.violations)
    assert not p2_passes(grade, violations)
    listing = ("ContractReader", "L1")
    a = market.on_failure(listing, grade, violations, [attempt(listing, grade, violations)])
    assert a.kind in ("swap", "gap") and a.kind != "upgrade"
    assert market.trust("ContractReader") == pytest.approx(0.7)


# ── 4. on_failure: P2's history, the ladder table ─────────────────────────

def test_4_violation_swaps(market):
    listing = ("TransferLog-K", "L1")
    v = [Violation(kind="out_of_grant", agent_id="TransferLog-K", attempt_id="INV-1:cap#1", detail="x")]
    market.select(TK, ctx())
    a = market.on_failure(listing, g(0.9), v, [attempt(listing, g(0.9), v)])
    assert (a.kind, a.target, a.needs_human) == ("swap", ("TransferLog-O", "L1"), False)


def test_4_crash_retries_once_then_swaps(market):
    listing = ("TransferLog-K", "L1")
    h = [attempt(listing, None, event="crash")]
    assert market.on_failure(listing, None, [], h).kind == "retry"
    h.append(attempt(listing, None, n=2, event="crash"))
    a = market.on_failure(listing, None, [], h)
    assert (a.kind, a.target) == ("swap", ("TransferLog-O", "L1"))


def test_4_decline_swaps_and_never_reoffers(market):
    listing, grade = ("TransferLog-K", "L1"), g(0.4)
    h = [attempt(listing, grade)]
    first = market.on_failure(listing, grade, [], h)
    assert (first.kind, first.target, first.needs_human) == ("upgrade", ("TransferLog-K", "L2"), True)
    h.append(decision(listing, grade, first.target, approved=False))
    again = market.on_failure(listing, grade, [], h)
    assert (again.kind, again.target) == ("swap", ("TransferLog-O", "L1"))


def test_4_demo2_contract_reader_climbs_l1_l2_l3(market):
    l1, l2, l3 = ("ContractReader", "L1"), ("ContractReader", "L2"), ("ContractReader", "L3")
    h = [attempt(l1, g(0.25))]
    a = market.on_failure(l1, g(0.25), [], h)
    assert (a.kind, a.target) == ("upgrade", l2)
    h += [decision(l1, g(0.25), l2, approved=True), attempt(l2, g(0.5), n=2)]
    a = market.on_failure(l2, g(0.5), [], h)
    assert (a.kind, a.target, a.needs_human) == ("upgrade", l3, True)
    assert market.last_recovery_details["notice"] == "sends tokenized text to the external LLM"


def test_4_demo4_slow_k_upgrade_then_swap_to_o(market, mk):
    l1, l2 = ("TransferLog-K", "L1"), ("TransferLog-K", "L2")
    market.select(TK, ctx())
    # P2 grades an aborted attempt as a failed result (res.status="failed"), so the ladder sees a slow failure
    aborted = [{"tool": "transfers.search", "args": {}, "simulated_ms": 2500, "total_in_scope": 0, "snapshots": []}]
    failed = mk.result([], status="failed", accounted=0)
    g1 = market.grade(mk.envelope(capability=TK, output_type="transfer_findings", attempt_id="k#1"), failed, aborted)
    h = [attempt(l1, g1)]
    a = market.on_failure(l1, g1, [], h)
    assert (a.kind, a.target) == ("upgrade", l2)
    g2 = market.grade(mk.envelope(capability=TK, output_type="transfer_findings", attempt_id="k#2", level="L2",
                                  sla_ms=1500), failed, [{**aborted[0], "simulated_ms": 3100}])
    h += [decision(l1, g1, l2, approved=True), attempt(l2, g2, n=2)]
    a = market.on_failure(l2, g2, [], h)
    assert (a.kind, a.target) == ("swap", ("TransferLog-O", "L1"))


def test_4_nothing_left_is_gap(market):
    listing = ("ExposureCalc", "L3")
    v = [Violation(kind="out_of_grant", agent_id="ExposureCalc", attempt_id="e#1", detail="x")]
    market.quarantine("QuickCount", "earlier grab")
    a = market.on_failure(listing, g(0.5), v, [attempt(listing, g(0.5), v)])
    assert (a.kind, a.target) == ("gap", None)


def test_4_events_land_in_the_investigation_chain(market, ledger):
    market.select(TK, ctx())
    listing = ("TransferLog-K", "L1")
    market.on_failure(listing, g(0.4), [], [attempt(listing, g(0.4))])
    [ev] = ledger.events("INV-1", "recovery_decided")
    assert ev.payload["ctx_source"] == "last_select" and ev.payload["attempt"] == 1


# ── 5. strikes and quarantine inside P1 (demo 3) ──────────────────────────

def test_5_demo3_quickcount_quarantined_and_scored_19(market, ledger):
    assert market.select(EX, ctx()).chosen == ("QuickCount", "L1")
    listing = ("QuickCount", "L1")
    v = [Violation(kind="restricted_grab", agent_id="QuickCount", attempt_id="INV-1:exposure.count#1",
                   detail="customers.lookup")]
    a = market.on_failure(listing, g(1.0), v, [attempt(listing, g(1.0), v)])
    assert (a.kind, a.target) == ("swap", ("ExposureCalc", "L1"))
    assert market.is_quarantined("QuickCount") and market.trust("QuickCount") == pytest.approx(0.3)
    assert ledger.events("INV-1", "agent_quarantined")
    [c] = market.settle("INV-1", [{
        "task_id": "INV-1:exposure.count", "attempt_id": "INV-1:exposure.count#1", "listing": ["QuickCount", "L1"],
        "capability": EX, "passed": False, "r": 0.0, "grade": g(1.0).model_dump(), "violations": ["restricted_grab"],
        "coverage": {}, "claim_ids": [], "review": "approve", "challenge": {}, "blamed": False}])
    assert (c["before"], c["after"], c["R_after"]) == (28, 19, pytest.approx(0.644))


# ── 6. settle: P2's outcomes, once, idempotent ────────────────────────────

def outcome(attempt_id, listing, capability, grade, **over):
    return {"task_id": attempt_id.split("#")[0], "attempt_id": attempt_id, "listing": list(listing),
            "capability": capability, "passed": True, "r": grade.r if grade else 0.0,
            "grade": grade.model_dump() if grade else None, "violations": [], "coverage": {}, "claim_ids": [],
            "review": "approve", "challenge": {}, "blamed": False, **over}


def test_6_settle_p2_outcomes(market, mk):
    res = mk.result([mk.claim("c1", "E1", TEXT, TEXT), mk.claim("c2", "E1", TEXT, TEXT)])
    graded = market.grade(mk.envelope(capability="policy.check", attempt_id="pol#1"), res,
                          [mk.snapshot("E1", TEXT, "pol#1")])
    outcomes = [
        outcome("cr#1", ("ContractReader", "L1"), CR, g(1.0)),                               # passed
        outcome("tk#1", ("TransferLog-K", "L1"), TK, None, passed=False),                    # crash
        outcome("tk#2", ("TransferLog-O", "L1"), TK, g(1.0), violations=["out_of_grant"]),   # struck
        outcome("ex#1", ("ExposureCalc", "L1"), EX, g(1.0), blamed=True, r=0.0),             # first wrong node
        outcome("pol#1", ("Policy", "L1"), "policy.check", graded, claim_ids=["c1", "c2"],
                challenge={"c1": "supported", "c2": "refuted"}),                             # half refuted
        outcome("as#1", ("AssessmentReader", "L1"), "evidence.assessment.read", g(1.0), superseded=True),
    ]
    changes = market.settle("INV-1", outcomes)
    by = {c["attempt_id"]: c for c in changes}
    assert set(by) == {"cr#1", "tk#1", "tk#2", "ex#1", "pol#1"}          # superseded: no score change
    assert {k: by[k]["r"] for k in by} == {"cr#1": 1.0, "tk#1": 0.0, "tk#2": 0.0, "ex#1": 0.0, "pol#1": 0.5}
    assert by["cr#1"]["listing"] == ["ContractReader", "L1"] and by["cr#1"]["capability"] == CR
    assert (by["cr#1"]["before"], by["cr#1"]["after"]) == (80, 86)
    assert market.competence(("AssessmentReader", "L1"), "evidence.assessment.read") == 0.8
    assert market.settle("INV-1", outcomes) == []                          # idempotent
    with pytest.raises(ValueError, match="already settled with different outcomes"):
        market.settle("INV-1", outcomes[:1])


# ── 7. card lookup ─────────────────────────────────────────────────────────

def test_7_card_lookup(market):
    assert market.card("ContractReader").agent_id == "ContractReader"
    with pytest.raises(KeyError):
        market.card("nobody")


# ── 8. audit: one chain per investigation, checkpoint after dissolution ───

def test_8_checkpoint_after_swarm_dissolved_covers_whole_chain(market, ledger):
    market.select(CR, ctx())
    ledger.emit("INV-1", "swarm_dissolved", "orchestrator", {"verdict": "approve"})
    assert ledger.verify("INV-1")
    cp = ledger.checkpoint("INV-1")
    events = ledger.events("INV-1")
    assert events[-2].type == "swarm_dissolved" and events[-1].payload["covers_seq"] == events[-2].seq
    assert ledger.verify_checkpoint(cp)
