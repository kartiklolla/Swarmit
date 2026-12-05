"""Every PLAN §6.3 recovery-ladder branch, the four-attempt cap and the history shape."""
import pytest

from swarm.contracts import Grade, Violation

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)

TK = "evidence.transfers.scan"
CR = "evidence.contract.review"


def g(q=1.0, f=1.0, reasons=()):
    return Grade(S=1, G=1, C=q, f=f, q=q, r=round(q * f, 6), reasons=list(reasons))


def att(agent, level, r, outcome, **extra):
    return {"listing": [agent, level], "r": r, "outcome": outcome, **extra}


def test_trust_strike_swaps_without_upgrade(market):
    v = Violation(kind="out_of_grant", agent_id="TransferLog-K", attempt_id="a1", detail="graph.neighbors")
    a = market.on_failure(("TransferLog-K", "L1"), g(0.2), [v], [])
    assert (a.kind, a.target, a.needs_human) == ("swap", ("TransferLog-O", "L1"), False)
    assert "no upgrade" in a.reason


def test_fabricated_citation_strike(market, mk):
    env = mk.envelope(capability=TK, output_type="transfer_findings")
    market.grade(env, mk.result([mk.claim("c1", "E9", "x", "x")]), [])
    vs = market.citation_violations("a1", "TransferLog-K")
    a = market.on_failure(("TransferLog-K", "L1"), market.grade_detail("a1").grade, vs, [])
    assert a.kind == "swap" and market.trust("TransferLog-K") == pytest.approx(0.7)


def test_quality_fail_asks_for_one_level_upgrade(market, ledger):
    a = market.on_failure(("ContractReader", "L1"), g(0.25, reasons=["Found 1 of 4 required items."]), [], [],
                          ctx={"investigation_id": "inv-2"})
    assert (a.kind, a.target, a.needs_human) == ("upgrade", ("ContractReader", "L2"), True)
    [ev] = ledger.events("inv-2", "recovery_decided")
    d = ev.payload["details"]
    assert d["from"] == ["ContractReader", "L1"] and d["to"] == ["ContractReader", "L2"]
    assert d["extra_cost"] == 2 and d["failed_checks"] == ["Found 1 of 4 required items."]
    assert "notice" not in d


def test_slow_asks_for_upgrade(market):
    a = market.on_failure(("TransferLog-K", "L1"), g(1.0, f=0.0), [], [])
    assert (a.kind, a.target, a.needs_human) == ("upgrade", ("TransferLog-K", "L2"), True)


def test_improved_but_failing_asks_again_and_flags_llm(market):
    hist = [att("ContractReader", "L1", 0.25, "quality", capability=CR),
            {"upgrade": ["ContractReader", "L2"], "decision": "approved"}]
    a = market.on_failure(("ContractReader", "L2"), g(0.5), [], hist)
    assert (a.kind, a.target) == ("upgrade", ("ContractReader", "L3"))
    assert market.last_recovery_details["notice"] == "sends tokenized text to the external LLM"


def test_upgrade_that_did_not_improve_swaps(market):
    """Demo 4: K L1 aborted, L2 approved and aborted again -> swap to O."""
    hist = [att("TransferLog-K", "L1", 0.0, "slow", capability=TK),
            {"upgrade": ["TransferLog-K", "L2"], "decision": "approved"}]
    a = market.on_failure(("TransferLog-K", "L2"), g(1.0, f=0.0), [], hist)
    assert (a.kind, a.target, a.needs_human) == ("swap", ("TransferLog-O", "L1"), False)
    assert "did not improve" in a.reason


@pytest.mark.parametrize("decision", ["declined", "timeout"])
def test_declined_or_timed_out_upgrade_swaps(market, decision):
    hist = [{"upgrade": ["TransferLog-K", "L2"], "decision": decision}]
    a = market.on_failure(("TransferLog-K", "L1"), g(1.0, f=0.5), [], hist)
    assert (a.kind, a.target) == ("swap", ("TransferLog-O", "L1"))
    assert decision in a.reason


def test_no_higher_level_swaps(market):
    a = market.on_failure(("QuickCount", "L1"), g(0.5), [], [])
    assert (a.kind, a.target) == ("swap", ("ExposureCalc", "L1"))


def test_ineligible_higher_level_counts_as_none(market):
    a = market.on_failure(("TransferLog-K", "L1"), g(0.5), [], [], ctx={"budget": {"cost": 2}})
    assert (a.kind, a.target) == ("swap", ("TransferLog-O", "L1"))


def test_crash_retries_once_then_swaps(market):
    a = market.on_failure(("TransferLog-K", "L1"), None, [], [])
    assert (a.kind, a.target, a.needs_human) == ("retry", ("TransferLog-K", "L1"), False)
    a = market.on_failure(("TransferLog-K", "L1"), None, [], [att("TransferLog-K", "L1", None, "hang")])
    assert (a.kind, a.target) == ("swap", ("TransferLog-O", "L1"))


def test_no_candidate_left_is_gap(market):
    a = market.on_failure(("TransferLog-K", "L1"), None, [], [att("TransferLog-O", "L1", 0.1, "quality"),
                                                              att("TransferLog-K", "L1", None, "crash")])
    assert (a.kind, a.target, a.needs_human) == ("gap", None, True)


def test_four_attempt_cap(market):
    """Demo 2 shape: L1, L2, L3 improve but fail; the 4th attempt (an L3 crash) may not retry."""
    hist = [att("ContractReader", "L1", 0.1, "quality"),
            {"upgrade": ["ContractReader", "L2"], "decision": "approved"},
            att("ContractReader", "L2", 0.2, "quality"),
            {"upgrade": ["ContractReader", "L3"], "decision": "approved"},
            att("ContractReader", "L3", 0.3, "quality")]
    a = market.on_failure(("ContractReader", "L3"), None, [], hist)
    assert (a.kind, a.target, a.needs_human) == ("gap", None, True)
    assert "attempt cap of 4" in a.reason
    a = market.on_failure(("ContractReader", "L3"), None, [], hist[:4])  # 3rd attempt: retry allowed
    assert a.kind == "retry"


def test_cap_applies_before_retry_and_upgrade(market):
    three = [att("A", "L1", 0, "quality"), att("B", "L1", 0, "quality"), att("C", "L1", 0, "quality")]
    for grade in (None, g(0.5)):
        a = market.on_failure(("TransferLog-K", "L1"), grade, [], three, capability=TK)
        assert a.kind == "gap" and "attempt cap" in a.reason
    a = market.on_failure(("TransferLog-K", "L1"), g(0.5), [], three[:2], capability=TK)
    assert a.kind == "upgrade"  # third attempt may still ask


def test_passing_attempt_is_rejected(market):
    with pytest.raises(ValueError, match="passing attempt"):
        market.on_failure(("TransferLog-K", "L1"), g(0.9), [], [])


def test_swap_respects_ctx_from_history(market, ledger):
    """The decline re-call: history is the context entry plus the decision, NOT the failed attempt itself
    (that one is the listing argument), so the attempt count stays 1."""
    node = {"ctx": {"investigation_id": "inv-h", "vendor_cap": 0}, "capability": TK}
    a = market.on_failure(("TransferLog-K", "L1"), g(0.5), [],
                          [node, {"upgrade": ["TransferLog-K", "L2"], "decision": "declined"}])
    assert a.kind == "gap"  # vendor cap 0 rules every replacement out
    [ev] = ledger.events("inv-h", "recovery_decided")
    assert ev.payload["attempt"] == 1 and ev.payload["ctx_source"] == "history"


def test_end_to_end_demo4_flow(market, mk, ledger):
    """select -> aborted -> human approves L2 -> aborted again -> swap -> settle -> next run picks O."""
    market.book.set_competence(("TransferLog-K", "L1"), TK, 0.93)
    ctx = {"investigation_id": "inv-4"}
    assert market.select(TK, ctx).chosen == ("TransferLog-K", "L1")
    res = mk.result([mk.claim("c1", "E1", "dob encrypted=false", "encrypted=false")])
    served = [mk.snapshot("E1", "dob encrypted=false"), {"kind": "budget_aborted"}]
    g1 = market.grade(mk.envelope(capability=TK, output_type="transfer_findings", investigation_id="inv-4"),
                      res, served)
    a1 = market.on_failure(("TransferLog-K", "L1"), g1, [], [], ctx=ctx)
    assert a1.kind == "upgrade" and a1.needs_human
    hist = [att("TransferLog-K", "L1", g1.r, "slow", capability=TK, ctx=ctx, attempt_id="a1"),
            {"upgrade": list(a1.target), "decision": "approved"}]
    served2 = [mk.snapshot("E1", "dob encrypted=false", attempt_id="a2"), {"kind": "budget_aborted"}]
    g2 = market.grade(mk.envelope(capability=TK, attempt_id="a2", level="L2", output_type="transfer_findings",
                                  investigation_id="inv-4"), res, served2)
    a2 = market.on_failure(("TransferLog-K", "L2"), g2, [], hist)
    assert (a2.kind, a2.target) == ("swap", ("TransferLog-O", "L1"))
    served3 = [mk.snapshot("E1", "dob encrypted=false", attempt_id="a3", simulated_ms=200)]
    g3 = market.grade(mk.envelope(capability=TK, attempt_id="a3", output_type="transfer_findings",
                                  investigation_id="inv-4"), res, served3)
    assert g3.r == 1
    changes = market.settle("inv-4", [
        {"attempt_id": "a1", "listing": ["TransferLog-K", "L1"]},
        {"attempt_id": "a2", "listing": ["TransferLog-K", "L2"]},
        {"attempt_id": "a3", "listing": ["TransferLog-O", "L1"]},
    ])
    assert [c["score_after"] for c in changes] == [65, 64, 90]
    assert market.select(TK, {}).chosen == ("TransferLog-O", "L1")
    assert ledger.verify("inv-4")


def test_decline_of_another_agents_upgrade_does_not_force_swap(market):
    """K's upgrade was declined and the node swapped to O; O's own failure still gets an upgrade offer."""
    hist = [att("TransferLog-K", "L1", 0.2, "quality", capability=TK),
            {"upgrade": ["TransferLog-K", "L2"], "decision": "declined"}]
    a = market.on_failure(("TransferLog-O", "L1"), g(0.4), [], hist)
    assert (a.kind, a.target, a.needs_human) == ("upgrade", ("TransferLog-O", "L2"), True)


@pytest.mark.parametrize("bad", [("TransferLog-K", "L1"), {"r": 0.1}, "crash"])
def test_malformed_history_is_rejected(market, bad):
    with pytest.raises(TypeError, match="history"):
        market.on_failure(("TransferLog-K", "L1"), None, [], [bad], capability=TK)
