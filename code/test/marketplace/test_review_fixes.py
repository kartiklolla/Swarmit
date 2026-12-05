"""Regression tests for the independent review findings. Calls use only the frozen Protocol signatures
(no keyword-only extras), the way the orchestrator (P2) will call the marketplace."""
import threading

import pytest

from swarm.contracts import Grade, Violation
from swarm.marketplace import AuditLedger, Grader, MarketplaceService

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)

TK = "evidence.transfers.scan"
CR = "evidence.contract.review"
TEXT = "real evidence text"


def g(q=1.0, f=1.0, reasons=()):
    return Grade(S=1, G=1, C=q, f=f, q=q, r=round(q * f, 6), reasons=list(reasons))


def _fabricating_result(mk, good, bad):
    claims = [mk.claim(f"c{i}", "E1", TEXT, TEXT) for i in range(good)]
    claims += [mk.claim(f"x{i}", "E9", "fake", "fake") for i in range(bad)]
    return mk.result(claims)


# 1. fabricated citations are punished through the Protocol alone

def test_fabrication_with_passing_q_still_strikes(market, mk):
    env = mk.envelope(investigation_id="inv-f")
    grade = market.grade(env, _fabricating_result(mk, 3, 1), [mk.snapshot("E1", TEXT)])
    assert grade.q == 0.75  # passes on quality alone...
    assert market.needs_recovery(grade, [])  # ...but must go to on_failure
    a = market.on_failure(("ContractReader", "L1"), grade, [], [{"ctx": {"investigation_id": "inv-f"}}])
    assert a.kind != "upgrade" and market.trust("ContractReader") == pytest.approx(0.7)
    [c] = market.settle("inv-f", [{"attempt_id": "a1", "listing": ["ContractReader", "L1"]}])
    assert c["r"] == 0  # the strike discarded the result


def test_fabrication_with_failing_q_is_a_strike_not_an_upgrade(market, mk):
    grade = market.grade(mk.envelope(), _fabricating_result(mk, 1, 1), [mk.snapshot("E1", TEXT)])
    a = market.on_failure(("ContractReader", "L1"), grade, [], [])
    assert a.kind == "gap" and "trust strike (fabricated_citation)" in a.reason  # no other contract reader


def test_needs_recovery():
    assert not MarketplaceService.needs_recovery(g(0.9))
    assert MarketplaceService.needs_recovery(None)
    assert MarketplaceService.needs_recovery(g(0.5))
    assert MarketplaceService.needs_recovery(g(1.0, f=0.5))
    assert MarketplaceService.needs_recovery(g(0.9), [Violation(kind="out_of_grant", agent_id="a",
                                                                attempt_id="x", detail="d")])


# 2. the first failure keeps the node's selection rules

def test_first_failure_uses_context_entry(market, ledger):
    ctx = {"investigation_id": "inv-c", "minimum_level": "L2"}
    assert market.select(TK, ctx).chosen == ("TransferLog-K", "L2")
    v = Violation(kind="out_of_grant", agent_id="TransferLog-K", attempt_id="a1", detail="x")
    a = market.on_failure(("TransferLog-K", "L2"), None, [v], [{"ctx": ctx, "capability": TK}])
    assert a.target == ("TransferLog-O", "L2")  # not L1: the minimum level survived
    assert ledger.events("inv-c", "recovery_decided") and ledger.events("inv-c", "score_changed")
    assert not ledger.events("marketplace", "recovery_decided")


def test_first_failure_falls_back_to_last_select_ctx(market, ledger):
    ctx = {"investigation_id": "inv-s", "minimum_level": "L2"}
    market.select(TK, ctx)
    v = Violation(kind="out_of_grant", agent_id="TransferLog-K", attempt_id="a1", detail="x")
    a = market.on_failure(("TransferLog-K", "L2"), None, [v], [])
    assert a.target == ("TransferLog-O", "L2")
    [ev] = ledger.events("inv-s", "recovery_decided")
    assert ev.payload["ctx_source"] == "last_select"


def test_upgrade_respects_budget_from_context(market):
    a = market.on_failure(("TransferLog-K", "L1"), g(0.5), [], [{"ctx": {"budget": {"cost": 2}}, "capability": TK}])
    assert a.kind == "swap"  # L2 costs 3 > 2, so no upgrade is offered


# 3. invalid input changes nothing

@pytest.mark.parametrize("call", [
    lambda m, v: m.on_failure(("QuickCount", "L1"), None, [v], ["bad"]),
    lambda m, v: m.on_failure(("QuickCount", "L9"), None, [v], []),
    lambda m, v: m.on_failure(("QuickCount", "L1"), None, [v], [{"capability": "no.such"}]),
])
def test_rejected_input_applies_no_strike(market, ledger, call):
    v = Violation(kind="restricted_grab", agent_id="QuickCount", attempt_id="q", detail="customers")
    with pytest.raises((TypeError, ValueError, KeyError)):
        call(market, v)
    assert market.trust("QuickCount") == 1.0 and not market.is_quarantined("QuickCount")
    assert not any(ledger.events(inv) for inv in ledger.investigations())


def test_passing_attempt_changes_nothing(market, ledger):
    with pytest.raises(ValueError, match="passing attempt"):
        market.on_failure(("TransferLog-K", "L1"), g(0.9), [], [])
    assert not ledger.investigations()


# 4. the agent cannot choose its own coverage denominator

@pytest.mark.parametrize("agent_scope", [None, 1, 10])
def test_agent_in_scope_is_ignored(mk, agent_scope):
    res = mk.result([mk.claim("c1", "E1", TEXT, TEXT)], accounted=1, in_scope=agent_scope)
    with_gateway = Grader().grade(mk.envelope(), res, [mk.snapshot("E1", TEXT, total_in_scope=4)]).grade
    assert with_gateway.C == 0.25


def test_scope_sums_distinct_calls_and_ignores_repeats(mk):
    res = mk.result([mk.claim("c1", "E1", TEXT, TEXT)], accounted=5)
    call_a = {"tool": "transfers.search", "args": {"vendor_ids": ["V-1"]}, "simulated_ms": 0,
              "total_in_scope": 5, "snapshots": []}
    call_b = {**call_a, "args": {"vendor_ids": ["V-2"]}}
    served = [mk.snapshot("E1", TEXT), call_a, call_b, dict(call_a)]  # call_a repeated
    assert Grader().grade(mk.envelope(), res, served).grade.C == 0.5  # 5 of (5 + 5), not of 15 or 5


# 5. one strike per attempt per violation kind

def test_several_fake_citations_are_one_strike(market, mk):
    grade = market.grade(mk.envelope(), _fabricating_result(mk, 0, 3), [mk.snapshot("E1", TEXT)])
    changes = market.record_violations(market.citation_violations("a1", "ContractReader"))
    assert len(changes) == 1 and changes[0]["count"] == 3
    assert market.trust("ContractReader") == pytest.approx(0.7) and not market.is_quarantined("ContractReader")
    market.on_failure(("ContractReader", "L1"), grade, [], [])  # same attempt again: no second strike
    assert market.trust("ContractReader") == pytest.approx(0.7)


# 6. "upgrade did not improve" survives a crash retry in between

def test_no_improvement_detected_across_a_retry(market):
    hist = [{"capability": TK},
            {"listing": ["TransferLog-K", "L1"], "r": 0.4, "outcome": "quality"},
            {"upgrade": ["TransferLog-K", "L2"], "decision": "approved"},
            {"listing": ["TransferLog-K", "L2"], "r": None, "outcome": "crash"}]
    a = market.on_failure(("TransferLog-K", "L2"), g(0.3), [], hist)
    assert (a.kind, a.target) == ("swap", ("TransferLog-O", "L1"))


# 7. late or unknown verdicts raise instead of being dropped

def test_late_verdict_raises_and_changes_nothing(market, mk):
    market.grade(mk.envelope(capability=CR, attempt_id="a1"), mk.result([mk.claim("c1", "E1", TEXT, TEXT)]),
                 [mk.snapshot("E1", TEXT, attempt_id="a1")])
    row = {"attempt_id": "a1", "listing": ["ContractReader", "L1"]}
    market.settle("inv", [row])
    before = market.competence(("ContractReader", "L1"), CR)
    assert market.settle("inv", [row]) == []  # the identical call again is a no-op
    with pytest.raises(ValueError, match="already settled with different outcomes"):
        market.settle("inv", [row, {"kind": "review", "rejected_claims": ["c1"]}])
    with pytest.raises(ValueError, match="no attempt in outcomes has"):
        market.settle("inv-2", [{"kind": "review", "rejected_claims": ["c1"]}])
    assert market.competence(("ContractReader", "L1"), CR) == before


# 9. a checkpoint always covers the event right before it

def test_checkpoint_covers_previous_event_under_concurrency():
    ledger = AuditLedger()
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            ledger.emit("inv", "tool_call", "gateway", {})
    threads = [threading.Thread(target=writer) for _ in range(4)]
    for t in threads:
        t.start()
    for _ in range(50):
        ledger.checkpoint("inv")
    stop.set()
    for t in threads:
        t.join()
    for e in ledger.events("inv", "audit_checkpoint"):
        assert e.payload["covers_seq"] == e.seq - 1
    assert ledger.verify("inv")


# 10. the P1 event-type guard is a real error

def test_non_p1_event_type_is_refused(market):
    with pytest.raises(ValueError, match="P1 may not emit tool_call"):
        market._emit("inv", "tool_call", {})


# 12. an empty snapshot hash never matches

def test_empty_snapshot_hash_never_matches(mk):
    claim = mk.claim("c1", "E1", TEXT, TEXT)
    claim.citations[0].snapshot_hash = ""
    served = [{"tool": "t", "args": {}, "simulated_ms": 0, "total_in_scope": 0,
               "snapshots": [{"evidence_id": "E1", "snapshot_hash": "", "text": TEXT}]}]
    d = Grader().grade(mk.envelope(), mk.result([claim]), served)
    assert d.grade.G == 0 and d.fabrications[0].startswith("unserved")
