"""P1 against P4's registry-file and gateway served() shapes, reproduced inline (no reads of data/ or gateway)."""
import pytest
import yaml

from swarm.contracts import EvidenceRecord, canonical_json, sha256_hex
from swarm.marketplace import QUALIFICATION_SEED, Grader, MarketplaceService, Registry

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)

# Same structure as data/registry/*.yaml: anchors, extra keys, bare seed_scores and access mappings.
CAPABILITIES_YAML = """
domain: third_party_risk
intake_types: [objective_spec, entity_set, time_window]
builtin_types: [claims]
capabilities:
  - id: evidence.contract.review
    ps_role: Evidence Retrieval
    description: Read contracts.
    consumes: [entity_set]
    produces: [contract_findings, vendor_ref]
    coverage: [incident_notification, subcontracting, encryption, audit_rights]
  - id: evidence.transfers.scan
    ps_role: Evidence Retrieval
    description: Scan transfer logs.
    consumes: [entity_set, time_window]
    produces: [transfer_findings]
    coverage: scope_count
  - id: regulatory.notification.assess
    ps_role: null
    description: Regulatory notice.
    consumes: [hypotheses]
    produces: [notification_view]
    coverage: none
"""

_AGENTS = [
    ("contract-reader", "harbor-inhouse", "evidence.contract.review", "[entity_set]",
     "[contract_findings, vendor_ref]", "lv_std", "internal"),
    ("transferlog-k", "Kestrel", "evidence.transfers.scan", "[entity_set, time_window]", "[transfer_findings]",
     "lv_std", "internal"),
    ("transferlog-o", "Orbis", "evidence.transfers.scan", "[entity_set, time_window]", "[transfer_findings]",
     "lv_std", "internal"),
    ("legal-counsel", "Lexbridge", "regulatory.notification.assess", "[hypotheses]", "[notification_view]",
     "lv_one", "restricted-privileged"),
]
AGENTS_YAML = """
x-levels:
  standard: &lv_std
    L1: {kind: deterministic, cost: 1, sla_ms: 2000, knobs: {top_k: 5}}
    L2: {kind: deterministic, cost: 2, sla_ms: 2000, knobs: {top_k: 20}}
    L3: {kind: llm, cost: 5, sla_ms: 2000, knobs: {top_k: 50}}
  single: &lv_one
    L1: {kind: deterministic, cost: 1, sla_ms: 2000, knobs: {top_k: 5}}
agents:
""" + "".join(f"""
  - agent_id: {a}
    vendor: {v}
    version: 1.0.0
    code_hash: pending
    capabilities: [{c}]
    consumes: {cons}
    produces: {prod}
    levels: *{lv}
    tools: []
    permissions: []
    data_classification_max: {dc}
    domains: [third_party_risk]
    example_tasks: [x]
    limitations: [y]
    health: up
""" for a, v, c, cons, prod, lv, dc in _AGENTS)

SEED_SCORES_YAML = """
# Seed competence R per (agent, level) for the one capability each agent has.
contract-reader:    {L1: 0.80, L2: 0.80, L3: 0.85}
transferlog-k:      {L1: 0.90, L2: 0.92, L3: 0.92}
transferlog-o:      {L1: 0.85, L2: 0.87, L3: 0.90}
legal-counsel:      {L1: 0.88}
"""

ACCESS_YAML = """
classes: [public, internal, restricted-pii, restricted-privileged]
grantable: [public, internal]
escalation:
  restricted-pii:
    approver_role: reviewer
    max_minutes: 30
    still_tokenized: true
  restricted-privileged: null
"""

TOOLS_YAML = "tools:\n  contracts.get: {data_class: internal}\n"


@pytest.fixture
def p4_dir(tmp_path):
    for name, text in [("capabilities.yaml", CAPABILITIES_YAML), ("agents.yaml", AGENTS_YAML),
                       ("seed_scores.yaml", SEED_SCORES_YAML), ("access.yaml", ACCESS_YAML),
                       ("tools.yaml", TOOLS_YAML)]:
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def test_registry_dir_loads_p4_shapes(p4_dir):
    reg = Registry.from_registry_dir(p4_dir)
    assert len(reg.cards()) == 4 and len(reg.capabilities()) == 3
    assert reg.seed("transferlog-k", "L2", "evidence.transfers.scan").R == 0.92
    assert reg.seed("legal-counsel", "L1", "regulatory.notification.assess").source == QUALIFICATION_SEED
    assert reg.coverage_rule("evidence.contract.review") == ["incident_notification", "subcontracting",
                                                             "encryption", "audit_rights"]
    assert reg.coverage_rule("evidence.transfers.scan") == "scope_count"
    assert reg.level_spec(("contract-reader", "L3")).kind == "llm"

    m = MarketplaceService(reg)
    assert m.select("evidence.transfers.scan", {}).chosen == ("transferlog-k", "L1")
    gap = m.select("regulatory.notification.assess", {})
    assert gap.candidates[0].rejected_because == "Needs restricted-privileged data, which is never granted to a swarm."
    assert gap.chosen is None


def test_unrecognised_registry_file_is_an_error(p4_dir):
    with pytest.raises(ValueError, match="not a registry document"):
        Registry.from_files(p4_dir)  # the whole directory includes tools.yaml
    with pytest.raises(FileNotFoundError):
        Registry.from_registry_dir(p4_dir / "missing")


def test_seed_scores_need_a_single_capability(mk):
    two = mk.card("Multi", "policy.check", [], ["policy_findings"]).model_copy(
        update={"capabilities": ["policy.check", "evidence.challenge"]})
    with pytest.raises(ValueError, match="exactly one capability"):
        Registry.from_dict({"capabilities": [c.model_dump() for c in mk.caps],
                            "agents": [two.model_dump(mode="json")], "seed_scores": {"Multi": {"L1": 0.5}}})


def test_bad_coverage_rule(mk):
    with pytest.raises(ValueError):
        Registry(mk.caps, coverage={"policy.check": "sometimes"})
    with pytest.raises(ValueError):
        Registry(mk.caps, coverage={"policy.check": []})


def _record(eid, text):
    return {"id": eid, "source": "contracts", "ts": None, "entity_ids": ["V-1"], "text": text,
            "classification": "internal", "fields": {}}


def _hash(rec):
    """P4's gateway.snapshot_hash: sha256 of the served (tokenized) record."""
    return sha256_hex(canonical_json(EvidenceRecord(**rec)))


def _gateway_call(records, ms=300, scope=None, tool="contracts.get"):
    """One served() entry exactly as P4's gateway builds it."""
    snaps = [{"evidence_id": r["id"], "snapshot_hash": _hash(r), "text": r["text"]} for r in records]
    return {"tool": tool, "args": {}, "simulated_ms": ms,
            "total_in_scope": len(records) if scope is None else scope, "snapshots": snaps}


def _cite(mk, claim_id, rec, quote, predicate):
    c = mk.claim(claim_id, rec["id"], rec["text"], quote)
    c.predicate = predicate
    c.citations[0].snapshot_hash = _hash(rec)
    return c


def test_grading_reads_nested_gateway_snapshots(mk, p4_dir):
    m = MarketplaceService(Registry.from_registry_dir(p4_dir))
    rec = _record("CT-1", "14.2 Supplier may subcontract printing to PrintNest.")
    res = mk.result([_cite(mk, "c1", rec, "may subcontract printing", "subcontracting")])
    llm_call = {"tool": "llm", "args": {}, "simulated_ms": 100, "total_in_scope": 0, "snapshots": []}
    g = m.grade(mk.envelope(sla_ms=2000), res, [_gateway_call([rec]), llm_call])
    assert g.G == 1 and m.citation_violations("a1", "contract-reader") == []
    # coverage: 1 of the 4 listed clause items is backed by a grounded claim
    assert g.C == 0.25
    assert ("Found 1 of 4 required items (missing: incident_notification, encryption, audit_rights)."
            in g.reasons)


def test_item_coverage_ignores_ungrounded_claims(mk):
    grader = Grader(coverage={"evidence.contract.review": ["a", "b"]})
    rec = _record("CT-1", "clause text")
    good = _cite(mk, "c1", rec, "clause text", "a")
    fake = _cite(mk, "c2", rec, "invented quote", "b")
    d = grader.grade(mk.envelope(), mk.result([good, fake]), [_gateway_call([rec])])
    assert d.grade.C == 0.5 and d.fabrications[0].startswith("quote_mismatch")


def test_gateway_abort_is_detected_from_summed_latency(mk, p4_dir):
    m = MarketplaceService(Registry.from_registry_dir(p4_dir))
    rec = _record("TR-1", "FD-3 dob encrypted=false")
    res = mk.result([_cite(mk, "c1", rec, "encrypted=false", "p")], accounted=1)
    env = mk.envelope(capability="evidence.transfers.scan", output_type="transfer_findings", sla_ms=2500)
    aborting = {"tool": "transfers.search", "args": {}, "simulated_ms": 4000, "total_in_scope": 0,
                "snapshots": []}
    g = m.grade(env, res, [_gateway_call([rec], ms=1200, scope=4), aborting])
    assert g.f == 0 and g.r == 0
    assert g.C == 0.25  # scope_count uses the gateway's 4, not the 0 on the aborting call


def test_coverage_none_rule(mk, p4_dir):
    m = MarketplaceService(Registry.from_registry_dir(p4_dir))
    rec = _record("N-1", "notice text")
    res = mk.result([_cite(mk, "c1", rec, "notice text", "p")], accounted=0, in_scope=9)
    env = mk.envelope(capability="regulatory.notification.assess", output_type="notification_view")
    assert m.grade(env, res, [_gateway_call([rec], scope=9)]).C == 1


def test_registry_domain_is_the_default_selection_domain(mk, p4_dir):
    card = mk.card("cardvendor-analyst", "evidence.contract.review", ["entity_set"],
                   ["contract_findings", "vendor_ref"], levels=("L1",), domains=["card_processing"])
    (p4_dir / "extra.yaml").write_text(
        yaml.safe_dump({"agents": [card.model_dump(mode="json")],
                        "seeds": [{"agent_id": "cardvendor-analyst", "level": "L1",
                                   "capability": "evidence.contract.review", "R": 0.99}]}), encoding="utf-8")
    reg = Registry.from_files(*(p4_dir / f for f in ("capabilities.yaml", "agents.yaml", "seed_scores.yaml",
                                                     "access.yaml", "extra.yaml")))
    assert reg.domain == "third_party_risk"
    rec = MarketplaceService(reg).rank("evidence.contract.review")  # no ctx["domain"]
    assert rec.chosen == ("contract-reader", "L1")  # higher-scored card_processing agent is out of domain
    [cv] = [c for c in rec.candidates if c.agent_id == "cardvendor-analyst"]
    assert "Covers card_processing only, not third_party_risk." in cv.rejected_because


def test_aborted_attempt_without_result_asks_for_upgrade(mk, p4_dir):
    m = MarketplaceService(Registry.from_registry_dir(p4_dir))
    env = mk.envelope(capability="evidence.transfers.scan", output_type="transfer_findings", sla_ms=2500,
                      investigation_id="inv-x")
    aborting = {"tool": "transfers.search", "args": {}, "simulated_ms": 5722, "total_in_scope": 0, "snapshots": []}
    g = m.grade(env, None, [aborting])
    assert (g.S, g.f, g.r) == (0, 0, 0)
    assert g.reasons == ["No result returned.", "Aborted at 2×SLA (5722 ms > 5000 ms)."]
    a = m.on_failure(("transferlog-k", "L1"), g, [], [], ctx={"investigation_id": "inv-x"})
    assert (a.kind, a.target, a.needs_human) == ("upgrade", ("transferlog-k", "L2"), True)
