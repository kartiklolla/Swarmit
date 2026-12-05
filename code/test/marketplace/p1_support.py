"""Inline fixtures for P1 tests: a small Harbor Bank roster shaped like PLAN §10.3. No P4 data files.

Not a conftest.py: under --import-mode=importlib pytest would import a conftest here as
``code.test.marketplace.conftest`` before configuring, registering a ``code`` package that shadows the
stdlib ``code`` module that pdb needs. Test modules import these fixtures explicitly instead.
"""
from types import SimpleNamespace

import pytest

from swarm.contracts import AgentCard, AgentResult, Capability, Citation, Claim, LevelSpec, TaskEnvelope
from swarm.marketplace import AuditLedger, MarketplaceService, Registry, Seed


def card(agent_id, capability, consumes, produces, levels=("L1", "L2", "L3"), costs=(1, 3, 10),
         sla=(1000, 1500, 4000), **over):
    kinds = {"L1": "deterministic", "L2": "deterministic", "L3": "llm"}
    all_levels = ("L1", "L2", "L3")
    specs = {lv: LevelSpec(kind=kinds[lv], cost=costs[all_levels.index(lv)], sla_ms=sla[all_levels.index(lv)])
             for lv in levels}
    body = dict(agent_id=agent_id, vendor="Harbor Bank", version="1.0", code_hash="h-" + agent_id,
                capabilities=[capability], consumes=list(consumes), produces=list(produces), levels=specs,
                tools=[], permissions=["read:internal"], data_classification_max="internal",
                domains=["third_party_risk"], example_tasks=[], limitations=[], health="up")
    body.update(over)
    return AgentCard(**body)


CAPS = [
    Capability(id="evidence.contract.review", description="contracts", consumes=["entity_set"],
               produces=["contract_findings", "vendor_ref"]),
    Capability(id="evidence.transfers.scan", description="transfer logs", consumes=["entity_set", "time_window"],
               produces=["transfer_findings"]),
    Capability(id="exposure.count", description="exposure", consumes=["entity_set", "dependency_graph"],
               produces=["exposure_count"]),
    Capability(id="evidence.assessment.read", description="assessments", consumes=["entity_set"],
               produces=["assessment_findings"]),
    Capability(id="policy.check", description="policy",
               consumes=["contract_findings", "assessment_findings", "taxonomy_class"], produces=["policy_findings"]),
    Capability(id="regulatory.notification.assess", description="reg notice", consumes=["hypotheses"],
               produces=["notification_view"]),
    Capability(id="evidence.challenge", description="challenge", consumes=["claims"], produces=["verdicts"]),
]


def roster():
    return [
        card("ContractReader", "evidence.contract.review", ["entity_set"], ["contract_findings", "vendor_ref"]),
        card("TransferLog-K", "evidence.transfers.scan", ["entity_set", "time_window"], ["transfer_findings"],
             vendor="KestrelSoft"),
        card("TransferLog-O", "evidence.transfers.scan", ["entity_set", "time_window"], ["transfer_findings"],
             vendor="Osprey Analytics"),
        card("QuickCount", "exposure.count", ["entity_set", "dependency_graph"], ["exposure_count"],
             levels=("L1",), vendor="QuickData Inc"),
        card("ExposureCalc", "exposure.count", ["entity_set", "dependency_graph"], ["exposure_count"]),
        card("AssessmentReader", "evidence.assessment.read", ["entity_set"], ["assessment_findings"]),
        card("CardVendorAnalyst", "evidence.assessment.read", ["entity_set"], ["assessment_findings"],
             levels=("L1",), domains=["card_vendors"], vendor="CardSure"),
        card("Policy", "policy.check", ["contract_findings", "assessment_findings", "taxonomy_class"],
             ["policy_findings"]),
        card("PolicyWatch", "policy.check", ["contract_findings", "assessment_findings", "taxonomy_class"],
             ["policy_findings"], levels=("L1",), health="down", vendor="PolicyWatch Ltd"),
        card("LegalCounsel", "regulatory.notification.assess", ["hypotheses"], ["notification_view"],
             levels=("L1",), data_classification_max="restricted-privileged", vendor="LexPartners"),
        card("Challenge", "evidence.challenge", ["claims"], ["verdicts"]),
    ]


SEEDS = [
    ("ContractReader", "L1", "evidence.contract.review", 0.80),
    ("ContractReader", "L2", "evidence.contract.review", 0.80),
    ("ContractReader", "L3", "evidence.contract.review", 0.85),
    ("TransferLog-K", "L1", "evidence.transfers.scan", 0.90),
    ("TransferLog-K", "L2", "evidence.transfers.scan", 0.92),
    ("TransferLog-O", "L1", "evidence.transfers.scan", 0.85),
    ("QuickCount", "L1", "exposure.count", 0.92),
    ("ExposureCalc", "L1", "exposure.count", 0.80),
    ("AssessmentReader", "L1", "evidence.assessment.read", 0.80),
    ("CardVendorAnalyst", "L1", "evidence.assessment.read", 0.95),
    ("Policy", "L1", "policy.check", 0.80),
    ("PolicyWatch", "L1", "policy.check", 0.95),
    ("LegalCounsel", "L1", "regulatory.notification.assess", 0.90),
]


def build_registry():
    return Registry(CAPS, roster(), [Seed(a, lv, c, r) for a, lv, c, r in SEEDS])


@pytest.fixture
def registry():
    return build_registry()


@pytest.fixture
def ledger():
    return AuditLedger()


@pytest.fixture
def market(registry, ledger):
    return MarketplaceService(registry, ledger)


def envelope(capability="evidence.contract.review", attempt_id="a1", level="L1", output_type="contract_findings",
             sla_ms=1000, investigation_id="inv-1"):
    return TaskEnvelope(task_id="t1", attempt_id=attempt_id, investigation_id=investigation_id,
                        capability=capability, level=level, objective="obj", inputs={}, allowed_tools=[],
                        scope={}, output_type=output_type, budget={"sla_ms": sla_ms, "cost": 10})


def snapshot(evidence_id, text, attempt_id="a1", simulated_ms=0, total_in_scope=0, tool="contracts.get"):
    """One served() call entry in P4's gateway shape, serving a single snapshot to ``attempt_id``."""
    from swarm.contracts import sha256_hex
    return {"tool": tool, "args": {"evidence_id": evidence_id}, "simulated_ms": simulated_ms,
            "total_in_scope": total_in_scope, "attempt_id": attempt_id,
            "snapshots": [{"evidence_id": evidence_id, "snapshot_hash": sha256_hex(text), "text": text}]}


def claim(claim_id, evidence_id, text, quote, derived_from=()):
    from swarm.contracts import sha256_hex
    return Claim(claim_id=claim_id, subject="vendor:V-07", predicate="p", polarity="supports",
                 statement="s " + claim_id, derived_from=list(derived_from),
                 citations=[Citation(evidence_id=evidence_id, snapshot_hash=sha256_hex(text), quote=quote)])


def result(claims, accounted=None, in_scope=None, status="done", artifacts=None):
    cov = {}
    if accounted is not None:
        cov["accounted"] = accounted
    if in_scope is not None:
        cov["in_scope"] = in_scope
    return AgentResult(status=status, claims=list(claims), artifacts=artifacts or {}, coverage=cov)


@pytest.fixture
def mk():
    """Builders for tests (conftest helpers are not importable under --import-mode=importlib)."""
    return SimpleNamespace(card=card, caps=CAPS, roster=roster, seeds=SEEDS, registry=build_registry,
                           envelope=envelope, snapshot=snapshot, claim=claim, result=result)
