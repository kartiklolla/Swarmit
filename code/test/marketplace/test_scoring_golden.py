"""PLAN §5.3 golden arithmetic, quarantine/reinstatement and score-driven reselection."""
import pytest

from swarm.contracts import Grade, Violation
from swarm.marketplace import score, update_competence

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)


def _grade(r):
    return Grade(S=1, G=1, C=r, f=1, q=r, r=r)


def _settle(market, inv, *rows):
    outcomes = [{"attempt_id": f"{inv}-{i}", "listing": list(lst), "capability": cap, "grade": _grade(r)}
                for i, (lst, cap, r) in enumerate(rows)]
    return market.settle(inv, outcomes)


CR, TK, TO = "evidence.contract.review", "evidence.transfers.scan", "evidence.transfers.scan"


def test_formula_helpers():
    assert update_competence(0.92, 0) == pytest.approx(0.644)
    assert score(0.3, 0.644) == 19
    assert score(1.0, 0.895) == 90  # 89.5 with float noise still rounds half-up


def test_plan_5_3_golden_table(market):
    # Demo 1
    s = _settle(market, "d1", (("ContractReader", "L1"), CR, 1.0), (("TransferLog-K", "L1"), TK, 1.0))
    assert [(c["score_before"], c["score_after"]) for c in s] == [(80, 86), (90, 93)]
    # Demo 2: L1 finds 1 of 4, L2 2 of 4, L3 (LLM) 4 of 4
    s = _settle(market, "d2", (("ContractReader", "L1"), CR, 0.25), (("ContractReader", "L2"), CR, 0.5),
                (("ContractReader", "L3"), CR, 1.0))
    assert [(c["score_before"], c["score_after"]) for c in s] == [(86, 68), (80, 71), (85, 90)]
    # Demo 4: K L1 aborted, K L2 aborted, O L1 passes
    s = _settle(market, "d4", (("TransferLog-K", "L1"), TK, 0.0), (("TransferLog-K", "L2"), TK, 0.0),
                (("TransferLog-O", "L1"), TO, 1.0))
    assert [(c["score_before"], c["score_after"]) for c in s] == [(93, 65), (92, 64), (85, 90)]


def test_quickcount_golden_restricted_grab(market, ledger):
    assert market.select("exposure.count", {}).chosen == ("QuickCount", "L1")  # top-ranked by its seed 92
    grab = Violation(kind="restricted_grab", agent_id="QuickCount", attempt_id="qc-1", detail="customers.lookup")
    action = market.on_failure(("QuickCount", "L1"), _grade(1.0), [grab],
                               [], ctx={"investigation_id": "d3"})
    assert action.kind == "swap" and action.target == ("ExposureCalc", "L1") and not action.needs_human
    assert market.trust("QuickCount") == pytest.approx(0.3)
    assert market.is_quarantined("QuickCount")
    # result discarded: even though the grade passed, the settled r is 0
    [c] = market.settle("d3", [{"attempt_id": "qc-1", "listing": ["QuickCount", "L1"],
                                "capability": "exposure.count", "grade": _grade(1.0)}])
    assert c["r"] == 0 and c["R_after"] == pytest.approx(0.644) and c["score_after"] == 19
    types = [e.type for e in ledger.events("d3")]
    assert "agent_quarantined" in types and types.count("score_changed") == 2


@pytest.mark.parametrize("kind, trust", [("out_of_grant", 0.7), ("fabricated_citation", 0.7),
                                         ("restricted_grab", 0.3)])
def test_strike_factors(market, kind, trust):
    market.record_violations([Violation(kind=kind, agent_id="Policy", attempt_id="x", detail="d")])
    assert market.trust("Policy") == pytest.approx(trust)
    assert market.is_quarantined("Policy") == (trust < 0.5)


def test_strikes_compound_and_apply_once(market):
    v = Violation(kind="out_of_grant", agent_id="Policy", attempt_id="x", detail="d")
    market.record_violations([v, v])
    market.record_violations([v])
    assert market.trust("Policy") == pytest.approx(0.7)
    market.record_violations([v.model_copy(update={"attempt_id": "y"})])
    assert market.trust("Policy") == pytest.approx(0.49) and market.is_quarantined("Policy")


def test_trust_is_per_agent_across_listings(market):
    market.record_violations([Violation(kind="out_of_grant", agent_id="ContractReader", attempt_id="x",
                                        detail="d")])
    assert market.score(("ContractReader", "L1"), CR) == 56
    assert market.score(("ContractReader", "L3"), CR) == 60


def test_quarantine_and_reinstatement(market, ledger):
    market.record_violations([Violation(kind="restricted_grab", agent_id="QuickCount", attempt_id="q",
                                        detail="customers")])
    assert market.rank("exposure.count").chosen == ("ExposureCalc", "L1")
    with pytest.raises(ValueError):
        market.reinstate("QuickCount", by="")
    assert market.reinstate("QuickCount", by="reviewer-1", note="vendor patched")
    assert not market.is_quarantined("QuickCount")
    assert market.trust("QuickCount") == pytest.approx(0.3)  # probation: trust kept
    assert market.rank("exposure.count").chosen == ("ExposureCalc", "L1")  # 28 < 80, but eligible again
    assert market.rank("exposure.count").candidates[1].rejected_because is None
    assert not market.reinstate("QuickCount", by="reviewer-1")  # not quarantined any more
    # the next strike on probation quarantines again
    market.record_violations([Violation(kind="out_of_grant", agent_id="QuickCount", attempt_id="q2", detail="d")])
    assert market.is_quarantined("QuickCount")
    [r] = ledger.events("marketplace", "agent_reinstated")
    assert r.payload["by"] == "reviewer-1"


def test_reinstate_can_reset_trust(market):
    market.quarantine("Policy", "manual")
    assert market.reinstate("Policy", by="ops", trust=0.6)
    assert market.trust("Policy") == 0.6 and market.rank("policy.check").chosen == ("Policy", "L1")


def test_selection_changes_after_scoring(market):
    """Demo 4: after K fails and O passes, the next run picks O."""
    market.book.set_competence(("TransferLog-K", "L1"), TK, 0.93)  # state after demo 1
    assert market.select("evidence.transfers.scan", {}).chosen == ("TransferLog-K", "L1")
    _settle(market, "d4", (("TransferLog-K", "L1"), TK, 0.0), (("TransferLog-K", "L2"), TK, 0.0),
            (("TransferLog-O", "L1"), TO, 1.0))
    rec = market.select("evidence.transfers.scan", {})
    assert rec.chosen == ("TransferLog-O", "L1")
    assert [c.score for c in rec.candidates[:2]] == [90, 65]


def test_settlement_applies_once_per_outcome(market):
    row = {"attempt_id": "a1", "listing": ["Policy", "L1"], "capability": "policy.check", "grade": _grade(0.0)}
    assert len(market.settle("i", [row])) == 1
    assert market.settle("i", [row]) == []
    assert market.competence(("Policy", "L1"), "policy.check") == pytest.approx(0.56)
