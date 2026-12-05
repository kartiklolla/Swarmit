import json

import pytest
import yaml

from swarm.marketplace import QUALIFICATION_SEED, MarketplaceService, Registry, Seed

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)


def _doc(mk):
    return {
        "capabilities": [c.model_dump() for c in mk.caps],
        "agents": [c.model_dump(mode="json") for c in mk.roster()],
        "seeds": [{"agent_id": a, "level": lv, "capability": c, "R": r} for a, lv, c, r in mk.seeds],
    }


def test_in_memory_registry_lists_listings_sorted(registry):
    assert [c.id for c in registry.capabilities()] == sorted(c.id for c in registry.capabilities())
    assert registry.listings("evidence.transfers.scan") == [
        ("TransferLog-K", "L1"), ("TransferLog-K", "L2"), ("TransferLog-K", "L3"),
        ("TransferLog-O", "L1"), ("TransferLog-O", "L2"), ("TransferLog-O", "L3")]
    assert registry.next_level(("QuickCount", "L1")) is None
    assert registry.next_level(("ContractReader", "L1")) == ("ContractReader", "L2")


def test_seeds_are_labelled_qualification_seed(market):
    row = next(r for r in market.scoreboard() if r["agent_id"] == "QuickCount")
    assert row["competence"] == 0.92 and row["score"] == 92
    assert row["competence_label"] == QUALIFICATION_SEED
    unseeded = next(r for r in market.scoreboard() if (r["agent_id"], r["level"]) == ("TransferLog-O", "L3"))
    assert unseeded["competence_label"].startswith("default")


def test_from_dict_and_yaml_json_files_agree(mk, tmp_path):
    doc = _doc(mk)
    from_dict = Registry.from_dict(doc)

    (tmp_path / "capabilities.yaml").write_text(yaml.safe_dump({"capabilities": doc["capabilities"]}))
    cards = tmp_path / "cards"
    cards.mkdir()
    for a in doc["agents"]:
        (cards / f"{a['agent_id']}.json").write_text(json.dumps(a))
    (tmp_path / "seeds.yml").write_text(yaml.safe_dump({"seeds": doc["seeds"]}))
    from_files = Registry.from_files(tmp_path / "capabilities.yaml", cards, tmp_path / "seeds.yml")

    for reg in (from_dict, from_files):
        assert [c.agent_id for c in reg.cards()] == sorted(a["agent_id"] for a in doc["agents"])
        assert reg.seed("QuickCount", "L1", "exposure.count").R == 0.92
    assert MarketplaceService(from_files).scoreboard() == MarketplaceService(from_dict).scoreboard()


def test_level_specs_section_and_mapping_forms(mk):
    agent = mk.card("Solo", "policy.check", ["contract_findings", "assessment_findings", "taxonomy_class"],
                    ["policy_findings"], levels=("L1",)).model_dump(mode="json")
    agent_id = agent.pop("agent_id")
    reg = Registry.from_dict({
        "capabilities": {c.id: c.model_dump(exclude={"id"}) for c in mk.caps},
        "agents": {agent_id: agent},
        "levels": {"Solo": {"L2": {"kind": "deterministic", "cost": 4, "sla_ms": 2000}}},
        "seeds": [{"agent_id": "Solo", "level": "L2", "capability": "policy.check", "grades": [1, 0.5]},
                  {"agent_id": "Solo", "level": "L1", "capability": "policy.check", "score": 70}],
    })
    assert reg.level_spec(("Solo", "L2")).cost == 4
    assert reg.seed("Solo", "L2", "policy.check").R == 0.75
    assert reg.seed("Solo", "L1", "policy.check").R == 0.7


@pytest.mark.parametrize("seed, msg", [
    ({"agent_id": "Ghost", "level": "L1", "capability": "policy.check", "R": 0.5}, "unknown agent"),
    ({"agent_id": "QuickCount", "level": "L2", "capability": "exposure.count", "R": 0.5}, "does not offer"),
    ({"agent_id": "QuickCount", "level": "L1", "capability": "policy.check", "R": 0.5}, "does not list"),
])
def test_bad_seeds_are_rejected(mk, seed, msg):
    with pytest.raises(ValueError, match=msg):
        Registry(mk.caps, mk.roster(), [Seed.from_dict(seed)])


def test_seed_needs_exactly_one_value():
    with pytest.raises(ValueError):
        Seed.from_dict({"agent_id": "a", "level": "L1", "capability": "c", "R": 0.5, "score": 50})
    with pytest.raises(ValueError):
        Seed.from_dict({"agent_id": "a", "level": "L1", "capability": "c", "R": 1.5})


def test_duplicates_rejected(mk):
    with pytest.raises(ValueError, match="duplicate agent"):
        Registry(mk.caps, mk.roster() + mk.roster()[:1])


def test_access_policy_drives_data_class_eligibility(mk):
    doc = _doc(mk)
    never = {"classes": ["public", "internal", "restricted-pii", "restricted-privileged"],
             "grantable": ["public", "internal"],
             "escalation": {"restricted-pii": {"approver_role": "reviewer"}, "restricted-privileged": None}}
    rec = MarketplaceService(Registry.from_dict({**doc, "access": never})).rank("regulatory.notification.assess")
    assert rec.chosen is None
    assert rec.candidates[0].rejected_because == "Needs restricted-privileged data, which is never granted to a swarm."
    # an escalation path (human-approved request_access) makes the class usable
    escalatable = {**never, "escalation": {"restricted-privileged": {"approver_role": "counsel"}}}
    reg = Registry.from_dict({**doc, "access": escalatable})
    assert MarketplaceService(reg).rank("regulatory.notification.assess").chosen == ("LegalCounsel", "L1")
    assert reg.data_class_problem("top-secret") == "Uses an unknown data class (top-secret)."


@pytest.mark.parametrize("access", [{"classes": []}, {"classes": ["a", "a"]},
                                    {"classes": ["a"], "grantable": ["b"]}])
def test_bad_access_policy(access):
    with pytest.raises(ValueError):
        Registry(access=access)
