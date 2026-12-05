import pytest

from swarm.marketplace import MarketplaceService, Registry, Seed, decision_hash

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)


def _reason(record, agent_id, level="L1"):
    return next(c for c in record.candidates if (c.agent_id, c.level) == (agent_id, level)).rejected_because


def test_every_listing_gets_a_candidate(market):
    rec = market.select("evidence.transfers.scan", {})
    assert len(rec.candidates) == 6
    assert rec.chosen == ("TransferLog-K", "L1")
    assert [c.agent_id for c in rec.candidates if c.rejected_because is None] == ["TransferLog-K", "TransferLog-O"]
    assert _reason(rec, "TransferLog-K", "L2") == "Starts at L1; L2 needs an approved upgrade."


def test_type_mismatch(mk):
    bad = mk.card("Blind", "evidence.transfers.scan", ["entity_set"], ["other"])
    reg = Registry(mk.caps, [bad])
    reason = _reason(MarketplaceService(reg).select("evidence.transfers.scan", {}), "Blind")
    assert "Does not accept time_window as input." in reason
    assert "Does not produce transfer_findings." in reason


def test_output_type_from_ctx(market):
    rec = market.select("evidence.contract.review", {"output_type": "risk_insight"})
    assert rec.chosen is None
    assert "Does not produce risk_insight." in _reason(rec, "ContractReader")


def test_permission_missing(market):
    rec = market.select("evidence.contract.review", {"required_permissions": ["read:contracts_admin"]})
    assert "Lacks permission read:contracts_admin." in _reason(rec, "ContractReader")


def test_data_class_and_capability_gap(market):
    rec = market.select("regulatory.notification.assess", {})
    assert rec.chosen is None and rec.rule.startswith("capability gap")
    assert (_reason(rec, "LegalCounsel")
            == "Needs restricted-privileged data; swarms are granted only public, internal.")
    ok = market.select("regulatory.notification.assess", {"data_clearance": "restricted-privileged"})
    assert ok.chosen == ("LegalCounsel", "L1")
    # classes are ordered; restricted-pii sits below restricted-privileged and does not cover it
    assert market.rank("regulatory.notification.assess", {"data_clearance": "restricted-pii"}).chosen is None


def test_domain(market):
    rec = market.select("evidence.assessment.read", {"domain": "third_party_risk"})
    assert rec.chosen == ("AssessmentReader", "L1")  # CardVendorAnalyst has a higher score but wrong domain
    assert _reason(rec, "CardVendorAnalyst") == "Covers card_vendors only, not third_party_risk."


def test_health(market, registry):
    rec = market.select("policy.check", {})
    assert rec.chosen == ("Policy", "L1")
    assert _reason(rec, "PolicyWatch") == "Health is down."
    registry.set_health("Policy", "degraded")
    assert market.rank("policy.check", {}).chosen is None


def test_quarantine(market):
    market.quarantine("QuickCount", "manual hold")
    rec = market.select("exposure.count", {})
    assert rec.chosen == ("ExposureCalc", "L1")
    assert _reason(rec, "QuickCount") == "Quarantined (manual hold)."


def test_budget(market):
    rec = market.select("evidence.contract.review", {"budget": {"cost": 0}})
    assert rec.chosen is None
    assert "Costs 1, more than the 0 left in the budget." in _reason(rec, "ContractReader")
    assert market.rank("evidence.contract.review", {"budget": 1}).chosen == ("ContractReader", "L1")


def test_maker_checker(mk):
    reg = Registry(mk.caps, [mk.card("Challenge", "evidence.challenge", ["claims"], ["verdicts"]),
                             mk.card("Challenge-B", "evidence.challenge", ["claims"], ["verdicts"])])
    rec = MarketplaceService(reg).select("evidence.challenge", {"producer_agents": ["Challenge"]})
    assert rec.chosen == ("Challenge-B", "L1")
    assert _reason(rec, "Challenge") == "Made claims this check would review (maker-checker)."


def test_vendor_cap(market):
    ctx = {"vendor_cap": 1, "vendor_counts": {"KestrelSoft": 1}}
    rec = market.select("evidence.transfers.scan", ctx)
    assert rec.chosen == ("TransferLog-O", "L1")
    assert _reason(rec, "TransferLog-K") == "KestrelSoft already supplies 1 of the 1 agents allowed per vendor."


def test_minimum_level(market):
    rec = market.select("evidence.contract.review", {"minimum_level": "L2"})
    assert rec.chosen == ("ContractReader", "L2")
    assert _reason(rec, "ContractReader", "L1") == "Below the minimum level L2."
    assert market.rank("exposure.count", {"minimum_level": "L2"}).chosen == ("ExposureCalc", "L2")


def test_unknown_capability_is_gap(market):
    rec = market.select("no.such.capability", {})
    assert rec.chosen is None and rec.candidates == []


def _tied(mk, cards, seeds):
    reg = Registry(mk.caps, cards, [Seed(a, "L1", "policy.check", r) for a, r in seeds])
    return MarketplaceService(reg).select("policy.check", {})


IN = ["contract_findings", "assessment_findings", "taxonomy_class"]


def test_tie_break_lower_cost_then_agent_id(mk):
    cards = [mk.card("Bravo", "policy.check", IN, ["policy_findings"], costs=(2, 3, 10)),
             mk.card("Alpha", "policy.check", IN, ["policy_findings"], costs=(5, 6, 10)),
             mk.card("Charlie", "policy.check", IN, ["policy_findings"], costs=(2, 3, 10))]
    rec = _tied(mk, cards, [("Alpha", 0.8), ("Bravo", 0.8), ("Charlie", 0.8)])
    eligible = [c.agent_id for c in rec.candidates if c.rejected_because is None]
    assert eligible == ["Bravo", "Charlie", "Alpha"]  # same score: cost 2 before 5, then lexical id
    assert rec.chosen == ("Bravo", "L1")


def test_tie_break_score_beats_cost(mk):
    cards = [mk.card("Cheap", "policy.check", IN, ["policy_findings"], costs=(1, 3, 10)),
             mk.card("Good", "policy.check", IN, ["policy_findings"], costs=(9, 10, 11))]
    assert _tied(mk, cards, [("Cheap", 0.80), ("Good", 0.81)]).chosen == ("Good", "L1")


def test_rounded_score_ties_fall_to_cost(mk):
    cards = [mk.card("A", "policy.check", IN, ["policy_findings"], costs=(5, 6, 10)),
             mk.card("B", "policy.check", IN, ["policy_findings"], costs=(1, 6, 10))]
    rec = _tied(mk, cards, [("A", 0.804), ("B", 0.796)])  # both round to 80
    assert rec.chosen == ("B", "L1")


def test_selection_is_deterministic_and_audited(market, ledger, registry):
    ctx = {"investigation_id": "inv-9"}
    a = market.select("policy.check", ctx)
    b = MarketplaceService(registry).select("policy.check", ctx)
    assert decision_hash(a) == decision_hash(b)
    types = [e.type for e in ledger.events("inv-9")]
    assert types[0] == "candidates_considered" and types[-1] == "agent_selected"
    assert types.count("candidate_rejected") == sum(1 for c in a.candidates if c.rejected_because)
    selected = ledger.events("inv-9", "agent_selected")[0]
    assert selected.payload["decision_hash"] == decision_hash(a)


def test_gap_emits_no_agent_selected(market, ledger):
    market.select("regulatory.notification.assess", {"investigation_id": "inv-g"})
    assert not ledger.events("inv-g", "agent_selected")


@pytest.mark.parametrize("bad", ["L4", "l1"])
def test_bad_minimum_level(market, bad):
    with pytest.raises(ValueError):
        market.rank("policy.check", {"minimum_level": bad})
