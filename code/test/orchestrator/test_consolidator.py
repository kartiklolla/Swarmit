"""Section 6: Challenge post-stage and the template insight."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import DEMO1, default_result  # noqa: E402
from p2_fakes import audit, gateway, host, make_orch, market, world  # noqa: E402,F401 - fixtures

from swarm.orchestrator.consolidator import find_contradictions, render_markdown


async def _demo1(make_orch, **cfg):
    orch = make_orch(**cfg)
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    return orch, inv


def test_contradiction_needs_same_subject_and_predicate():
    base = {"agent_id": "A", "capability": "c", "statement": "s"}
    claims = [{**base, "claim_id": "1", "subject": "feed:FD-3", "predicate": "encrypted_in_transit",
               "polarity": "supports", "value": "true"},
              {**base, "claim_id": "2", "subject": "feed:FD-3", "predicate": "encrypted_in_transit",
               "polarity": "refutes", "value": "false"},
              {**base, "claim_id": "3", "subject": "feed:FD-9", "predicate": "encrypted_in_transit",
               "polarity": "refutes", "value": "false"}]
    out = find_contradictions(claims)
    assert len(out) == 1 and [s["claim_id"] for s in out[0]["sides"]] == ["1", "2"]


async def test_challenge_is_maker_checker_and_runs_on_all_claims(make_orch, market, host):
    orch, inv = await _demo1(make_orch)
    cap, ctx = next(x for x in market.select_calls if x[0] == "evidence.challenge")
    assert "AssessmentReader" in ctx["producers"] and "TransferLog-K" in ctx["producers"]
    env = next(e for e in host.envelopes if e.capability == "evidence.challenge")
    assert len(env.inputs["claims"]) == 9


async def test_demo1_insight_has_both_conflicts_gap_and_open_questions(make_orch, audit):
    orch, inv = await _demo1(make_orch)
    ins = orch.get(inv)["insight"]
    assert {(k["subject"], k["predicate"]) for k in ins["contradictions"]} == {
        ("vendor:V-07", "attests_encryption_in_transit vs unencrypted_transfer"),
        ("vendor:V-07", "breach_notice_compliant")}
    assert len(audit.of(inv, "contradiction_found")) == 2
    assert [g["capability"] for g in ins["gaps"]] == ["regulatory.notification.assess"]
    assert any("regulatory.notification.assess" in q for q in ins["open_questions"])
    assert any("attests_encryption_in_transit vs unencrypted_transfer" in q for q in ins["open_questions"])
    assert {h["id"] for h in ins["hypotheses"]} == {"H1", "H2"}
    assert "third_party.fourth_party.assess" in {s["capability"] for s in ins["swarm"]}
    # 1.0 x 0.9^1 gap x 0.95^2 contradictions
    assert ins["confidence"] == round(0.9 * 0.95 ** 2, 3)
    assert all(f["citations"] for f in ins["findings"])


async def test_refuted_claim_is_listed_unsupported_and_drops_out_of_contradictions(make_orch, world):
    def challenger(env, w):
        res = default_result(env, w)
        for v in res.artifacts["verdicts"]:
            if v["claim_id"] == "evidence.assessment.read:1":   # the "encrypted in transit" attestation
                v.update(verdict="refuted", reason="transfer logs show dob sent unencrypted")
        return res
    world.scripts["Challenge"] = challenger
    orch, inv = await _demo1(make_orch)
    ins = orch.get(inv)["insight"]
    assert [u["claim_id"] for u in ins["unsupported"]] == ["evidence.assessment.read:1"]
    assert "refuted" in ins["unsupported"][0]["why"]
    assert {k["predicate"] for k in ins["contradictions"]} == {"breach_notice_compliant"}


async def test_incomplete_coverage_is_reported_as_evidence_gap(make_orch, world):
    def partial(env, w):
        res = default_result(env, w)
        res.coverage = {"accounted": 10, "in_scope": 12}   # e.g. two weeks of transfer logs missing
        return res
    world.scripts["TransferLog-K"] = partial
    orch, inv = await _demo1(make_orch)
    ev = [g for g in orch.get(inv)["insight"]["gaps"] if g["kind"] == "evidence"]
    assert ev == [{"kind": "evidence", "capability": "evidence.transfers.scan",
                   "reason": "covered 10 of 12 items in scope"}]


async def test_insight_hash_is_stable_across_identical_runs(make_orch):
    orch = make_orch()
    a, b = await orch.investigate(DEMO1, "analyst"), None
    await orch.wait(a)
    b = await orch.investigate(DEMO1, "analyst")
    await orch.wait(b)
    assert orch.get(a)["insight_hash"] == orch.get(b)["insight_hash"]
    md = orch.get(a)["insight_markdown"]
    assert "## Contradictions" in md and "Decision hash" in md


# ── issue #11: multi-valued predicates, opposing predicates (same rule as P3's Challenge) ──

def _c(cid, subject, predicate, value, polarity="supports"):
    return {"claim_id": cid, "agent_id": "A", "capability": "c", "statement": "s", "subject": subject,
            "predicate": predicate, "value": value, "polarity": polarity}


def test_multi_valued_predicates_are_sets_not_conflicts():
    """The four false positives from the real demo-1 run in issue #11."""
    claims = [_c("1", "V-07", "receives_field", "name"), _c("2", "V-07", "receives_field", "dob"),
              _c("3", "V-07", "receives_field", "address"),
              _c("4", "V-07", "unencrypted_transfer", "address"), _c("5", "V-07", "unencrypted_transfer", "dob"),
              _c("6", "V-07", "subcontracting", "permitted"), _c("7", "V-07", "subcontracting", "restricted"),
              _c("8", "V-07", "exposure_path", "FD-1", "refutes"), _c("9", "V-07", "exposure_path", "FD-3")]
    assert find_contradictions(claims) == []


def test_same_value_with_opposite_polarity_conflicts():
    claims = [_c("1", "V-07", "exposure_path", "FD-3"), _c("2", "V-07", "exposure_path", "FD-3", "refutes")]
    (k,) = find_contradictions(claims)
    assert k["predicate"] == "exposure_path" and [s["claim_id"] for s in k["sides"]] == ["1", "2"]


def test_yes_no_answers_conflict_whatever_the_spelling():
    claims = [_c("1", "V-07", "breach_notice_compliant", "true"),
              _c("2", "V-07", "breach_notice_compliant", "false", "refutes"),
              _c("3", "V-07", "attests_subcontractors", "yes"), _c("4", "V-07", "attests_subcontractors", "True")]
    assert [k["predicate"] for k in find_contradictions(claims)] == ["breach_notice_compliant"]


def test_encryption_attestation_contradicts_unencrypted_transfers():
    claims = [_c("as", "V-07", "attests_encryption_in_transit", "yes"),
              _c("t1", "V-07", "unencrypted_transfer", "dob"), _c("t2", "V-07", "unencrypted_transfer", "address"),
              _c("other", "V-19", "unencrypted_transfer", "dob")]
    (k,) = find_contradictions(claims)
    assert k["subject"] == "V-07" and k["predicate"] == "attests_encryption_in_transit vs unencrypted_transfer"
    assert [s["claim_id"] for s in k["sides"]] == ["as", "t1", "t2"]
    # an attestation of "no encryption" doesn't contradict the logs
    assert find_contradictions([_c("as", "V-07", "attests_encryption_in_transit", "no"), claims[1]]) == []
