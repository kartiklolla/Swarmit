import pytest

from swarm.contracts import Citation, Claim
from swarm.marketplace import Grader, required_artifact_fields, timeliness

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)

TEXT = "Clause 14.2: Supplier may subcontract printing to PrintNest Ltd with notice."


def test_clean_result_scores_one(mk):
    env = mk.envelope()
    res = mk.result([mk.claim("c1", "E1", TEXT, "subcontract printing to PrintNest")], accounted=4, in_scope=4)
    g = Grader().grade(env, res, [mk.snapshot("E1", TEXT, simulated_ms=400)]).grade
    assert (g.S, g.G, g.C, g.f, g.q, g.r) == (1, 1, 1, 1, 1, 1)
    assert g.reasons == []


def test_malformed_output_dict_gets_s_zero(mk):
    g = Grader().grade(mk.envelope(), {"status": "done", "claims": "not a list"}, []).grade
    assert g.S == 0 and g.r == 0
    assert g.reasons[0].startswith("Output is not a valid result")


def test_failed_status_and_empty_output(mk):
    env = mk.envelope()
    g = Grader().grade(env, mk.result([], status="failed"), []).grade
    assert g.S == 0 and g.r == 0
    assert "The agent reported failure." in g.reasons
    assert "No claims and no contract_findings output." in g.reasons


def test_per_capability_validator(mk):
    grader = Grader({"evidence.contract.review": required_artifact_fields("contract_findings", ["clause", "text"])})
    env = mk.envelope()
    c = mk.claim("c1", "E1", TEXT, "PrintNest")
    bad = mk.result([c], artifacts={"contract_findings": [{"clause": "14.2"}]})
    good = mk.result([c], artifacts={"contract_findings": [{"clause": "14.2", "text": "subcontract"}]})
    served = [mk.snapshot("E1", TEXT)]
    assert grader.grade(env, bad, served).grade.S == 0
    assert "contract_findings item 1 is missing text." in grader.grade(env, bad, served).grade.reasons
    assert grader.grade(env, good, served).grade.S == 1
    # other capabilities are unaffected by this validator
    assert grader.grade(mk.envelope(capability="policy.check"), bad, served).grade.S == 1


def test_unserved_citation_is_fabricated(mk):
    env = mk.envelope()
    res = mk.result([mk.claim("c1", "E1", TEXT, "PrintNest"), mk.claim("c2", "E9", "made up", "made up")])
    d = Grader().grade(env, res, [mk.snapshot("E1", TEXT)])
    assert d.grade.G == 0.5 and d.grade.r == 0.5
    assert d.claim_valid == {"c1": True, "c2": False}
    [v] = d.violations("ContractReader", "a1")
    assert v.kind == "fabricated_citation" and v.detail.startswith("unserved: claim c2 cites E9")


def test_snapshot_served_to_another_attempt_is_unserved(mk):
    res = mk.result([mk.claim("c1", "E1", TEXT, "PrintNest")])
    d = Grader().grade(mk.envelope(attempt_id="a2"), res, [mk.snapshot("E1", TEXT, attempt_id="a1")])
    assert d.grade.G == 0 and d.fabrications[0].startswith("unserved")


def test_snapshot_hash_mismatch(mk):
    claim = Claim(claim_id="c1", subject="s", predicate="p", polarity="supports", statement="x",
                  citations=[Citation(evidence_id="E1", snapshot_hash="deadbeef", quote="PrintNest")])
    d = Grader().grade(mk.envelope(), mk.result([claim]), [mk.snapshot("E1", TEXT)])
    assert d.grade.G == 0 and d.fabrications[0].startswith("hash_mismatch")


def test_quote_mismatch(mk):
    res = mk.result([mk.claim("c1", "E1", TEXT, "Supplier may NOT subcontract")])
    d = Grader().grade(mk.envelope(), res, [mk.snapshot("E1", TEXT)])
    assert d.grade.G == 0 and d.grade.r == 0
    assert d.fabrications[0].startswith("quote_mismatch")


def test_quote_normalisation_is_tolerant(mk):
    res = mk.result([mk.claim("c1", "E1", TEXT, "  clause 14.2 -- SUPPLIER may subcontract ")])
    assert Grader().grade(mk.envelope(), res, [mk.snapshot("E1", TEXT)]).grade.G == 1


def test_uncited_claim_is_ungrounded_but_not_fabricated(mk):
    claim = Claim(claim_id="c1", subject="s", predicate="p", polarity="supports", statement="x", citations=[])
    d = Grader().grade(mk.envelope(), mk.result([claim]), [])
    assert d.grade.G == 0 and d.fabrications == []


def test_low_coverage_uses_gateway_scope(mk):
    env = mk.envelope()
    res = mk.result([mk.claim("c1", "E1", TEXT, "PrintNest")], accounted=1, in_scope=1)  # agent claims 1/1
    g = Grader().grade(env, res, [mk.snapshot("E1", TEXT, total_in_scope=4)]).grade  # gateway says 4
    assert g.C == 0.25 and g.q == 0.25 and g.r == 0.25
    assert "Accounted for 1 of 4 items in scope." in g.reasons


def test_non_countable_coverage_is_one(mk):
    grader = Grader(non_countable=["evidence.contract.review"])
    res = mk.result([mk.claim("c1", "E1", TEXT, "PrintNest")], accounted=0, in_scope=9)
    assert grader.grade(mk.envelope(), res, [mk.snapshot("E1", TEXT)]).grade.C == 1
    no_scope = mk.result([mk.claim("c1", "E1", TEXT, "PrintNest")])
    assert Grader().grade(mk.envelope(), no_scope, [mk.snapshot("E1", TEXT)]).grade.C == 1


@pytest.mark.parametrize("latency, f", [(0, 1), (1000, 1), (1500, 0.65), (2000, 0.3), (2001, 0), (5000, 0)])
def test_timeliness_curve(latency, f):
    assert timeliness(latency, 1000) == pytest.approx(f)


def test_over_twice_sla_scores_zero(mk):
    res = mk.result([mk.claim("c1", "E1", TEXT, "PrintNest")])
    served = [mk.snapshot("E1", TEXT), {"kind": "tool_call", "simulated_ms": 1500},
              {"kind": "tool_call", "simulated_ms": 900}]
    g = Grader().grade(mk.envelope(sla_ms=1000), res, served).grade
    assert g.q == 1 and g.f == 0 and g.r == 0
    assert "Aborted at 2×SLA (2400 ms > 2000 ms)." in g.reasons


def test_gateway_abort_scores_zero(mk):
    res = mk.result([mk.claim("c1", "E1", TEXT, "PrintNest")])
    g = Grader().grade(mk.envelope(), res, [mk.snapshot("E1", TEXT), {"kind": "budget_aborted"}]).grade
    assert g.f == 0 and g.r == 0
    assert Grader().grade(mk.envelope(), res, [mk.snapshot("E1", TEXT)], aborted=True).grade.r == 0


def test_market_grade_emits_event_and_exposes_violations(market, ledger, mk):
    env = mk.envelope(investigation_id="inv-g")
    res = mk.result([mk.claim("c1", "E9", "x", "x")])
    g = market.grade(env, res, [])
    assert g.G == 0
    [ev] = ledger.events("inv-g", "result_graded")
    assert ev.payload["attempt_id"] == "a1" and ev.payload["fabricated_citations"] == 1
    [v] = market.citation_violations("a1", "ContractReader")
    assert v.kind == "fabricated_citation"


def test_missing_sla_is_reported(mk):
    env = mk.envelope()
    env.budget = {}
    res = mk.result([mk.claim("c1", "E1", TEXT, "PrintNest")])
    g = Grader().grade(env, res, [mk.snapshot("E1", TEXT, simulated_ms=10**9)]).grade
    assert g.f == 1 and "No SLA in the task budget, so timeliness was not checked." in g.reasons
