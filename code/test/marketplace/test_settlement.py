"""settle(): Challenge refutations, reviewer rejections with blame propagation, and discarded results."""
import pytest

from swarm.marketplace import first_wrong_node

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)

POL, AR, CR = "policy.check", "evidence.assessment.read", "evidence.contract.review"


def _grade_attempt(market, mk, attempt_id, capability, claims_spec):
    """Grade an attempt whose claims all cite valid served evidence, with given derived_from links."""
    text = "Cobalt attests all data encrypted in transit"
    claims = [mk.claim(cid, "E1", text, "encrypted in transit", derived_from=parents) for cid, parents in claims_spec]
    env = mk.envelope(capability=capability, attempt_id=attempt_id, output_type="x")
    return market.grade(env, mk.result(claims), [mk.snapshot("E1", text, attempt_id=attempt_id)])


def test_challenge_refutation_lowers_grounding(market, mk):
    _grade_attempt(market, mk, "a1", AR, [("c1", []), ("c2", [])])
    [c] = market.settle("inv", [{"attempt_id": "a1", "listing": ["AssessmentReader", "L1"]},
                                {"kind": "challenge", "refuted_claims": ["c2"]}])
    assert c["r"] == 0.5 and c["R_after"] == pytest.approx(0.8 + 0.3 * (0.5 - 0.8))
    assert "challenge refuted claims" in c["reasons"]


def test_rejected_claim_blames_first_wrong_producer(market, mk):
    # AssessmentReader c1 (refuted by Challenge) -> Policy p1 derived from c1 -> reviewer rejects p1
    _grade_attempt(market, mk, "a1", AR, [("c1", [])])
    _grade_attempt(market, mk, "a2", POL, [("p1", ["c1"])])
    changes = market.settle("inv", [
        {"attempt_id": "a1", "listing": ["AssessmentReader", "L1"]},
        {"attempt_id": "a2", "listing": ["Policy", "L1"]},
        {"kind": "challenge", "refuted_claims": ["c1"]},
        {"kind": "review", "rejected_claims": ["p1"]},
    ])
    by = {c["agent_id"]: c for c in changes}
    assert by["AssessmentReader"]["r"] == 0
    assert any("first wrong node" in r for r in by["AssessmentReader"]["reasons"])
    assert by["Policy"]["r"] == 1  # faithfully derived; not blamed


def test_rejection_without_wrong_ancestor_blames_producer(market, mk):
    _grade_attempt(market, mk, "a1", AR, [("c1", [])])
    _grade_attempt(market, mk, "a2", POL, [("p1", ["c1"])])
    changes = market.settle("inv", [
        {"attempt_id": "a1", "listing": ["AssessmentReader", "L1"]},
        {"attempt_id": "a2", "listing": ["Policy", "L1"]},
        {"kind": "review", "rejected_claims": ["p1"]},
    ])
    by = {c["agent_id"]: c["r"] for c in changes}
    assert by == {"AssessmentReader": 1, "Policy": 0}


def test_explicit_claims_in_outcome(market):
    grade = {"S": 1, "G": 1, "C": 1, "f": 1, "q": 1, "r": 1}
    changes = market.settle("inv", [
        {"attempt_id": "x1", "listing": ["ContractReader", "L1"], "capability": CR, "grade": grade,
         "claims": [{"claim_id": "k1", "derived_from": [], "valid": False},
                    {"claim_id": "k2", "derived_from": [], "valid": True}]},
        {"attempt_id": "x2", "listing": ["Policy", "L1"], "capability": POL, "grade": grade,
         "claims": [{"claim_id": "k3", "derived_from": ["k2", "k1"]}]},
        {"rejected_claims": ["k3"]},
    ])
    by = {c["agent_id"]: c["r"] for c in changes}
    assert by == {"ContractReader": 0, "Policy": 1}  # k1 is ungrounded, so the chain's first wrong node


def test_discarded_flag_and_unknown_outcome(market):
    grade = {"S": 1, "G": 1, "C": 1, "f": 1, "q": 1, "r": 1}
    [c] = market.settle("inv", [{"attempt_id": "z", "listing": ["Policy", "L1"], "capability": POL,
                                 "grade": grade, "discarded": True}])
    assert c["r"] == 0
    with pytest.raises(ValueError):
        market.settle("inv", [{"something": 1}])
    with pytest.raises(ValueError, match="no grade"):
        market.settle("inv-2", [{"attempt_id": "never-graded", "listing": ["Policy", "L1"], "capability": POL}])


def test_settle_emits_score_changed(market, ledger):
    grade = {"S": 1, "G": 1, "C": 1, "f": 1, "q": 1, "r": 1}
    market.settle("inv-s", [{"attempt_id": "z", "listing": ["Policy", "L1"], "capability": POL, "grade": grade}])
    [e] = ledger.events("inv-s", "score_changed")
    assert e.payload["score_before"] == 80 and e.payload["score_after"] == 86


def test_first_wrong_node_is_root_most_and_cycle_safe():
    parents = {"d": ["c"], "c": ["b"], "b": ["a"], "a": ["d"]}
    assert first_wrong_node("d", {"d": ["c"], "c": ["b"], "b": ["a"]}, {"b", "c"}) == "b"
    assert first_wrong_node("d", {"d": ["c"], "c": ["b"], "b": ["a"]}, {"d"}) == "d"
    assert first_wrong_node("d", parents, {"a"}) in {"a", "d"}  # terminates on a cycle


@pytest.mark.parametrize("listing, cap", [(["Ghost", "L1"], POL), (["QuickCount", "L2"], "exposure.count"),
                                          (["Policy", "L1"], CR)])
def test_settle_rejects_unknown_listing(market, listing, cap):
    grade = {"S": 1, "G": 1, "C": 1, "f": 1, "q": 1, "r": 1}
    with pytest.raises(ValueError, match="is not a listing"):
        market.settle("inv", [{"attempt_id": "z", "listing": listing, "capability": cap, "grade": grade}])


def test_repeated_claim_ids_resolve_to_latest_attempt(market, mk):
    """Retries re-emit the same claim ids: a plain id means the latest attempt; "attempt:claim" is explicit."""
    _grade_attempt(market, mk, "a1", AR, [("c1", [])])          # failed attempt, superseded
    _grade_attempt(market, mk, "a2", AR, [("c1", [])])          # the result that reached the blackboard
    _grade_attempt(market, mk, "a3", POL, [("p1", ["c1"])])
    changes = market.settle("inv", [{"attempt_id": "a1", "listing": ["AssessmentReader", "L1"]},
                                    {"attempt_id": "a2", "listing": ["AssessmentReader", "L2"]},
                                    {"attempt_id": "a3", "listing": ["Policy", "L1"]},
                                    {"kind": "challenge", "refuted_claims": ["c1"]},
                                    {"kind": "review", "rejected_claims": ["p1"]}])
    by = {c["attempt_id"]: c["r"] for c in changes}
    assert by == {"a1": 1, "a2": 0, "a3": 1}  # blame lands on a2's c1 only


def test_qualified_claim_reference(market, mk):
    _grade_attempt(market, mk, "a1", AR, [("c1", [])])
    _grade_attempt(market, mk, "a2", AR, [("c1", [])])
    changes = market.settle("inv", [{"attempt_id": "a1", "listing": ["AssessmentReader", "L1"]},
                                    {"attempt_id": "a2", "listing": ["AssessmentReader", "L2"]},
                                    {"kind": "review", "rejected_claims": ["a1:c1"]}])
    assert {c["attempt_id"]: c["r"] for c in changes} == {"a1": 0, "a2": 1}
