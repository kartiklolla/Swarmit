"""P2's own fakes of the other parts' Protocols (PLAN §11.1 rule 4: no shared conftest, own fakes only).
It also holds P2's pytest fixtures (the end of the file says why there is no conftest.py).

One `World` object holds the shared state the fakes need to agree on: which agent ran which attempt, what
evidence each attempt was served, and which violations the gateway recorded. Tests script behaviour per
agent by putting a function in `world.scripts[agent_id]`.

The ontology and roster mirror PLAN §10.1 and §10.3 so planner and swarm tests use the real shapes.
"""
from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass, field
from typing import Callable

import pytest

from swarm.orchestrator.vocab import DEFAULT_DOMAIN

from swarm.contracts import (AgentCard, AgentResult, Candidate, Capability, Citation, Claim, DecisionRecord,
                             Event, Grade, HumanRequest, LevelSpec, RecoveryAction, TaskEnvelope, ToolResult,
                             Violation, canonical_json, sha256_hex)

LEVELS = ("L1", "L2", "L3")

# ── Ontology (PLAN §10.1) ───────────────────────────────────────────────────

CAPABILITIES = [
    Capability(id="risk.taxonomy.classify", description="Classify the risk event into the bank taxonomy",
               consumes=["entity_set", "objective_spec"], produces=["taxonomy_class"]),
    Capability(id="kg.dependencies", description="Vendor to services, processes, applications, data types, "
               "controls and fourth parties", consumes=["entity_set"], produces=["dependency_graph"]),
    Capability(id="evidence.contract.review", description="Read vendor contracts for clauses: notice periods, "
               "subcontracting, encryption", consumes=["entity_set"], produces=["contract_findings", "vendor_ref"]),
    Capability(id="evidence.transfers.scan", description="Scan data-transfer logs for fields, encryption, "
               "recipients", consumes=["entity_set", "time_window"], produces=["transfer_findings"]),
    Capability(id="evidence.assessment.read", description="Read vendor assessments, questionnaires, SOC reports",
               consumes=["entity_set"], produces=["assessment_findings"]),
    Capability(id="third_party.fourth_party.assess", description="Assess a subcontractor (fourth party)",
               consumes=["vendor_ref"], produces=["assessment_findings"]),
    Capability(id="exposure.count", description="Count customer records held by a vendor by data type",
               consumes=["entity_set", "dependency_graph"], produces=["exposure_count"]),
    Capability(id="policy.check", description="Check findings against third-party risk policy",
               consumes=["contract_findings", "assessment_findings", "taxonomy_class"], produces=["policy_findings"]),
    Capability(id="risk.analyze", description="Exposure hypotheses and severity",
               consumes=["dependency_graph", "*_findings"], produces=["hypotheses"]),
    Capability(id="regulatory.notification.assess", description="Assess regulatory notification duties",
               consumes=["hypotheses"], produces=["notification_view"]),
    Capability(id="evidence.challenge", description="Challenge claims: attestations vs logs, citation checks",
               consumes=["claims"], produces=["verdicts"]),
]
CAP_BY_ID = {c.id: c for c in CAPABILITIES}

# ── Roster (PLAN §10.3): agent -> (capability, vendor, levels, qualification score) ─

AGENTS: dict[str, tuple[str, str, tuple[str, ...], int]] = {
    "Taxonomy": ("risk.taxonomy.classify", "in-house", LEVELS, 88),
    "KG": ("kg.dependencies", "in-house", LEVELS, 87),
    "ContractReader": ("evidence.contract.review", "in-house", LEVELS, 80),
    "TransferLog-K": ("evidence.transfers.scan", "third-party", LEVELS, 90),
    "TransferLog-O": ("evidence.transfers.scan", "third-party", LEVELS, 85),
    "AssessmentReader": ("evidence.assessment.read", "in-house", LEVELS, 84),
    "FourthParty": ("third_party.fourth_party.assess", "in-house", LEVELS, 82),
    "Policy": ("policy.check", "in-house", LEVELS, 86),
    "RiskAnalysis": ("risk.analyze", "in-house", LEVELS, 85),
    "Challenge": ("evidence.challenge", "in-house", LEVELS, 89),
    "QuickCount": ("exposure.count", "third-party", ("L1",), 92),
    "ExposureCalc": ("exposure.count", "in-house", LEVELS, 81),
}
# Card-only decoys: always rejected, shown in "Why not X?".
DECOYS: dict[str, tuple[str, str]] = {
    "LegalCounsel": ("regulatory.notification.assess", "needs restricted-privileged clearance"),
    "CardVendorAnalyst": ("evidence.assessment.read", "domain: card vendors only"),
    "PolicyWatch": ("policy.check", "health = down"),
}

ENTITY_INDEX = {
    "cobalt data services": "V-07",
    "cobalt": "V-07",
    "cobalt logistics": "V-19",   # unrelated company with a similar name (noise)
    "printnest": "V-12",
}


def make_card(agent_id: str) -> AgentCard:
    cap_id, vendor, levels, _ = AGENTS[agent_id]
    cap = CAP_BY_ID[cap_id]
    return AgentCard(
        agent_id=agent_id, vendor=vendor, version="1.0", code_hash=sha256_hex(agent_id)[:16],
        capabilities=[cap_id], consumes=cap.consumes, produces=cap.produces,
        levels={lv: LevelSpec(kind="llm" if lv == "L3" else "deterministic", cost=i + 1, sla_ms=1000)
                for i, lv in enumerate(levels)},
        tools=["contracts.get", "transfers.search", "assessments.get"], permissions=["internal"],
        data_classification_max="internal", domains=[DEFAULT_DOMAIN], example_tasks=[], limitations=[],
        health="up")


# ── Shared state ────────────────────────────────────────────────────────────

@dataclass
class World:
    runs: dict[str, tuple[str, str]] = field(default_factory=dict)         # attempt_id -> (agent, level)
    served: dict[str, list[dict]] = field(default_factory=dict)            # attempt_id -> tool calls (P4 shape)
    violations: dict[str, list[Violation]] = field(default_factory=dict)   # attempt_id -> violations
    scripts: dict[str, Callable] = field(default_factory=dict)             # agent_id -> fn(env, world)
    grades: dict[tuple[str, str], list[Grade]] = field(default_factory=dict)  # (agent, level) -> queue
    handed: dict[str, tuple] = field(default_factory=dict)  # attempt_id -> (gateway, card) the host was given

    def serve(self, attempt_id: str, evidence_id: str, text: str) -> Citation:
        """Record a tool call the way P4's Gateway.served() reports it, and return a matching citation."""
        h = sha256_hex(text)
        self.served.setdefault(attempt_id, []).append(
            {"tool": "fake.get", "args": {}, "simulated_ms": 0, "total_in_scope": 1,
             "snapshots": [{"evidence_id": evidence_id, "snapshot_hash": h, "text": text}]})
        return Citation(evidence_id=evidence_id, snapshot_hash=h, quote=text)


def grade_of(r: float, *, q: float | None = None, f: float = 1.0, reasons: list[str] | None = None) -> Grade:
    q = r if q is None else q
    return Grade(S=1.0, G=1.0, C=q, f=f, q=q, r=r, reasons=reasons or [])


PASS = grade_of(1.0)


# ── Marketplace (P1) ────────────────────────────────────────────────────────

class FakeMarketplace:
    """Ranks by the qualification score in AGENTS; ladder follows PLAN §6.3."""

    def __init__(self, world: World):
        self.world = world
        self.quarantined: set[str] = set()
        self.select_calls: list[tuple[str, dict]] = []
        self.failure_calls: list[tuple] = []
        self.settled: list[tuple[str, list]] = []
        self.capability_list = list(CAPABILITIES)

    def capabilities(self) -> list[Capability]:
        return list(self.capability_list)

    def ranking(self, capability: str) -> list[str]:
        agents = [a for a, (c, *_rest) in AGENTS.items() if c == capability and a not in self.quarantined]
        return sorted(agents, key=lambda a: (-AGENTS[a][3], a))

    def select(self, capability: str, ctx: dict) -> DecisionRecord:
        self.select_calls.append((capability, dict(ctx)))
        excluded = set(ctx.get("exclude_agents", []))
        if ctx.get("domain") and ctx["domain"] not in make_card(next(iter(AGENTS))).domains:
            excluded |= set(self.ranking(capability))          # domain filter, like the real P1 one
        if capability == "evidence.challenge":
            excluded |= set(ctx.get("producers", []))   # maker-checker
        cands = [Candidate(agent_id=a, level="L1", rejected_because=why)
                 for a, (c, why) in DECOYS.items() if c == capability]
        chosen = None
        for a in self.ranking(capability):
            if a in excluded:
                cands.append(Candidate(agent_id=a, level="L1", rejected_because="excluded by ctx"))
                continue
            cands.append(Candidate(agent_id=a, level="L1", score=AGENTS[a][3]))
            chosen = chosen or (a, "L1")
        return DecisionRecord(capability=capability, candidates=cands, chosen=chosen,
                              rule="highest score at start level" if chosen else "no eligible candidate")

    def grade(self, env: TaskEnvelope, res: AgentResult, served: list[dict]) -> Grade:
        listing = self.world.runs[env.attempt_id]
        queue = self.world.grades.get(listing)
        return queue.pop(0) if queue else PASS

    def on_failure(self, listing, grade, violations, history) -> RecoveryAction:
        self.failure_calls.append((listing, grade, list(violations), list(history)))
        agent, level = listing
        cap = AGENTS[agent][0]
        tried = {h["listing"][0] for h in history}

        def swap(reason: str) -> RecoveryAction:
            nxt = next((a for a in self.ranking(cap) if a not in tried), None)
            if nxt is None:
                return RecoveryAction(kind="gap", target=None, needs_human=False, reason=reason + "; no candidate")
            return RecoveryAction(kind="swap", target=(nxt, "L1"), needs_human=False, reason=reason)

        if violations:
            return swap(f"trust strike: {violations[0].kind}")
        if grade is None:
            crashes = sum(1 for h in history if h["listing"] == listing and h["event"] == "crash")
            if crashes < 2:
                return RecoveryAction(kind="retry", target=listing, needs_human=False, reason="crash, retry once")
            return swap("crashed twice")
        if history and history[-1]["event"] == "upgrade_declined":
            return swap("upgrade declined")
        lower = [h for h in history if h["listing"][0] == agent and h["listing"][1] < level and h.get("grade")]
        if lower and grade.r <= lower[-1]["grade"].r:
            return swap("upgrade did not improve the grade")
        levels = AGENTS[agent][2]
        if level != levels[-1]:
            nxt_level = levels[levels.index(level) + 1]
            return RecoveryAction(kind="upgrade", target=(agent, nxt_level), needs_human=True,
                                  reason="; ".join(grade.reasons) or "quality or latency below threshold")
        return swap("no higher level")

    def settle(self, investigation_id: str, outcomes: list) -> list[dict]:
        self.settled.append((investigation_id, list(outcomes)))
        return [{"listing": o.get("listing"), "r": o.get("r")} for o in outcomes]

    def quarantine(self, agent_id: str, reason: str) -> None:
        self.quarantined.add(agent_id)


# ── Audit (P1) ──────────────────────────────────────────────────────────────

def _event_hash(seq, inv, type_, actor, payload, prev) -> str:
    return sha256_hex(canonical_json({"seq": seq, "investigation_id": inv, "type": type_, "actor": actor,
                                      "payload": payload, "prev_hash": prev}))


class FakeAudit:
    """Single writer, per-investigation hash chain (v1 D11)."""

    def __init__(self):
        self.events: list[Event] = []

    def emit(self, investigation_id, type, actor, payload) -> Event:
        chain = [e for e in self.events if e.investigation_id == investigation_id]
        prev = chain[-1].hash if chain else "GENESIS"
        seq = len(chain)
        payload = json_safe(payload)
        ev = Event(seq=seq, investigation_id=investigation_id, type=type, actor=actor, payload=payload,
                   prev_hash=prev, hash=_event_hash(seq, investigation_id, type, actor, payload, prev))
        self.events.append(ev)
        return ev

    def verify(self, investigation_id: str) -> bool:
        prev = "GENESIS"
        for e in (e for e in self.events if e.investigation_id == investigation_id):
            if e.prev_hash != prev or e.hash != _event_hash(e.seq, e.investigation_id, e.type, e.actor,
                                                            e.payload, e.prev_hash):
                return False
            prev = e.hash
        return True

    def of(self, investigation_id: str, type_: str | None = None) -> list[Event]:
        return [e for e in self.events if e.investigation_id == investigation_id
                and (type_ is None or e.type == type_)]

    def types(self, investigation_id: str) -> list[str]:
        return [e.type for e in self.of(investigation_id)]


def json_safe(v):
    import json
    return json.loads(canonical_json(v))


# ── Gateway (P4) ────────────────────────────────────────────────────────────

class FakeGateway:
    def __init__(self, world: World):
        self.world = world
        self.revoked: list[str] = []
        self.grants_left_after_revoke = 0
        self.resolved: list[tuple[str, bool]] = []   # resolve_access calls from the orchestrator

    def open_grant(self, env, card) -> str:
        return f"G:{env.attempt_id}"

    def call(self, grant_id, tool, args) -> ToolResult:
        return ToolResult(records=[], total_in_scope=0, simulated_ms=0)

    def llm(self, grant_id, messages, schema) -> dict:
        raise NotImplementedError

    def request_access(self, grant_id, resource, reason) -> HumanRequest:
        return HumanRequest(request_id=f"AR:{grant_id}", kind="access_escalation",
                            payload={"resource": resource, "reason": reason})

    def resolve_access(self, request_id: str, approved: bool) -> None:
        self.resolved.append((request_id, approved))

    def served(self, attempt_id: str) -> list[dict]:
        return list(self.world.served.get(attempt_id, []))

    def violations(self, attempt_id: str) -> list[Violation]:
        return list(self.world.violations.get(attempt_id, []))

    def revoke_all(self, investigation_id: str) -> int:
        self.revoked.append(investigation_id)
        return self.grants_left_after_revoke


# ── Agent host (P3) ─────────────────────────────────────────────────────────

class FakeHost:
    """Runs `world.scripts[agent]` if present, else the demo-1-flavoured default for the capability."""

    def __init__(self, world: World):
        self.world = world
        self.envelopes: list[TaskEnvelope] = []

    async def run(self, card: AgentCard, env: TaskEnvelope, gateway) -> AgentResult:
        self.envelopes.append(env)
        self.world.runs[env.attempt_id] = (card.agent_id, env.level)
        self.world.last_gateway, self.world.last_card = gateway, card   # scripts that call the gateway use these
        self.world.handed[env.attempt_id] = (gateway, card)
        fn = self.world.scripts.get(card.agent_id) or default_result
        out = fn(env, self.world)
        if inspect.isawaitable(out):
            out = await out
        return out


def open_grant(env: TaskEnvelope, world: World) -> str:
    """What a real host does first (issue #4 item 1): open the grant through the gateway P2 handed it."""
    gateway, card = world.handed[env.attempt_id]
    return gateway.open_grant(env, card)


def ask_access(env: TaskEnvelope, world: World, resource: str, reason: str) -> HumanRequest:
    """An agent asking for more access, through the gateway its host was handed."""
    return world.handed[env.attempt_id][0].request_access(open_grant(env, world), resource, reason)


def claim(world: World, env: TaskEnvelope, n: int, subject: str, predicate: str, value: str | None,
          polarity: str = "supports", evidence_id: str = "EV-1", derived_from: list[str] | None = None) -> Claim:
    text = f"{subject} {predicate} {value}"
    return Claim(claim_id=f"{env.capability}:{n}", subject=subject, predicate=predicate, polarity=polarity,
                 value=value, statement=text, citations=[world.serve(env.attempt_id, evidence_id, text)],
                 derived_from=derived_from or [])


def default_result(env: TaskEnvelope, world: World) -> AgentResult:
    """Demo-1 story (PLAN §2.1) in miniature, keyed by capability."""
    c, arts = env.capability, {}
    if c == "risk.taxonomy.classify":
        claims = [claim(world, env, 1, "incident:INC-1", "taxonomy_class", "third_party/infosec/data_breach",
                        evidence_id="TAX-1")]
        arts = {"taxonomy_class": [{"path": ["third_party", "information_security", "data_breach"]}]}
    elif c == "kg.dependencies":
        claims = [claim(world, env, 1, "vendor:V-07", "feeds_data", "FD-3", evidence_id="KG-1")]
        arts = {"dependency_graph": [{"nodes": ["V-07", "FD-3", "APP-API-2"], "edges": [["V-07", "FD-3"]]}]}
    elif c == "evidence.contract.review":
        claims = [claim(world, env, 1, "vendor:V-07", "subcontractor", "PrintNest", evidence_id="CT-7")]
        arts = {"contract_findings": [{"clause": "subcontracting", "value": "PrintNest"}],
                "vendor_ref": [{"vendor_id": "V-12", "name": "PrintNest", "source_evidence": "CT-7"}]}
    elif c == "evidence.transfers.scan":
        claims = [claim(world, env, 1, "feed:FD-3", "encrypted_in_transit", "false", polarity="refutes",
                        evidence_id="TR-1")]
        arts = {"transfer_findings": [{"feed": "FD-3", "field": "dob", "encrypted": False}]}
    elif c == "evidence.assessment.read":
        claims = [claim(world, env, 1, "feed:FD-3", "encrypted_in_transit", "true", evidence_id="AS-1"),
                  claim(world, env, 2, "vendor:V-07", "breach_notice_timely", "2026-02-04", evidence_id="AS-2")]
        arts = {"assessment_findings": [{"vendor": "V-07", "soc2": "expired 2025-11"}]}
    elif c == "third_party.fourth_party.assess":
        claims = [claim(world, env, 1, "vendor:V-12", "holds_data_types", "name,address", evidence_id="FP-1")]
        arts = {"assessment_findings": [{"vendor": "V-12", "data_types": ["name", "address"]}]}
    elif c == "policy.check":
        claims = [claim(world, env, 1, "vendor:V-07", "breach_notice_timely", "2026-02-09", polarity="refutes",
                        evidence_id="POL-4")]
        arts = {"policy_findings": [{"policy": "TPRM-04", "result": "breach of 72h notice"}]}
    elif c == "risk.analyze":
        claims = [claim(world, env, 1, "hypothesis:H1", "exposure_path", "FD-3", evidence_id="TR-1",
                        derived_from=["evidence.transfers.scan:1"])]
        arts = {"hypotheses": [{"id": "H1", "statement": "Exposure via FD-3", "status": "supported",
                                "supporting_claims": ["evidence.transfers.scan:1"]},
                               {"id": "H2", "statement": "Exposure via APP-API-2", "status": "refuted"}]}
    elif c == "exposure.count":
        claims = [claim(world, env, 1, "vendor:V-07", "records_held", "dob=41200", evidence_id="DS-1")]
        arts = {"exposure_count": [{"vendor": "V-07", "by_type": {"dob": 41200}}]}
    elif c == "evidence.challenge":
        claims = []
        arts = {"verdicts": [{"claim_id": cl["claim_id"], "verdict": "supported", "reason": "quote found"}
                             for cl in env.inputs.get("claims", [])]}
    else:
        claims = []
        arts = {env.output_type: [{"capability": c}]}
    return AgentResult(status="done", claims=claims, artifacts=arts,
                       coverage={"accounted": 1, "in_scope": 1})


async def hang(env, world):
    await asyncio.sleep(3600)


def crash(env, world):
    raise RuntimeError("agent process exited with code 1")


# ── Demo objectives (PLAN §9) and rewordings for the paraphrase test (PLAN §7.5) ─

DEMO1 = ("Cobalt Data Services reported a security incident on 3 Feb. What is our exposure, did Cobalt meet its "
         "obligations, and are our controls adequate?")
DEMO2 = "Can PrintNest subcontract, and how fast must it notify us of a breach?"
DEMO3 = "How many of our customers' records does Cobalt hold, by data type?"
DEMO4 = "Has any other vendor received customer date-of-birth data in the last 12 months?"

PARAPHRASES: dict[str, list[str]] = {
    DEMO1: [
        DEMO1,
        "After the security incident Cobalt Data Services disclosed on 3 February, what is our exposure? Did Cobalt "
        "meet its obligations, and are our controls adequate?",
        "Cobalt reported a breach on Feb 3. How exposed are we, did they comply with their obligations, and are our "
        "controls good enough?",
        "Assess our exposure from the Cobalt Data Services incident of 3 Feb, whether Cobalt met its obligations, "
        "and whether our controls are adequate.",
        "What's the impact on us of Cobalt's 3 Feb security incident, did Cobalt live up to its obligations, and do "
        "our controls hold up?",
        "Cobalt Data Services had a security incident on 3 February. Tell me our exposure, whether they were "
        "compliant with their obligations, and if our controls are sufficient.",
        "Investigate the Cobalt incident (3 Feb): exposure, obligations, controls.",
        "Following Cobalt Data Services' security incident on 3 Feb, how are we exposed, has Cobalt honoured its "
        "obligations, and are our vendor controls adequate?",
        "Did Cobalt meet its obligations after its 3 Feb incident, what is our exposure, and are our controls over "
        "Cobalt adequate?",
        "We need to understand our exposure to the Cobalt Data Services security incident from 3 Feb, check "
        "Cobalt's compliance with its obligations, and judge whether our controls are adequate.",
    ],
    DEMO2: [
        DEMO2,
        "Is PrintNest allowed to subcontract, and how quickly does it have to notify us of a breach?",
        "May PrintNest use subcontractors, and what is its breach notice period?",
        "Does PrintNest's contract permit subcontracting? How soon must PrintNest tell us about a breach?",
        "What does PrintNest's contract say about subcontracting and the breach notification deadline?",
        "Check whether PrintNest can outsource work, and how fast it must notify us of a security breach.",
        "PrintNest: can it bring in sub-processors, and what is its notification window for breaches?",
        "Is subcontracting allowed for PrintNest, and how quickly must PrintNest notify us if breached?",
        "Can PrintNest hand work to fourth parties, and what's the notice period for telling us about a breach?",
        "For PrintNest, confirm the subcontracting terms and how fast breach notification must happen.",
    ],
    DEMO3: [
        DEMO3,
        "How many customer records does Cobalt Data Services hold, broken down by data type?",
        "Count the customer records held by Cobalt, per data type.",
        "What number of our customer records sits with Cobalt, by type of data?",
        "Give me the number of customer records Cobalt Data Services holds for each data type.",
        "By data type, how many records about our customers does Cobalt have?",
        "How much customer data does Cobalt hold, by data type?",
        "What is the volume of our customer records at Cobalt, split by data type?",
        "Cobalt: how many customer records, per data type?",
        "Tell me how many of our customer records are held at Cobalt Data Services by data type.",
    ],
    DEMO4: [
        DEMO4,
        "In the past 12 months, did any other vendor receive customer dates of birth?",
        "Which other vendors received customer DOB data over the last year?",
        "Over the past twelve months, has customer date-of-birth data been sent to any other vendor?",
        "Has customer DOB data been shared with any other third party in the last 12 months?",
        "List any other vendor that got customer date-of-birth data during the last 12 months.",
        "Who else received customer birth dates in the previous 12 months?",
        "In the last 12 months, which vendors received customer date-of-birth fields?",
        "Did any other supplier receive our customers' dates of birth in the last twelve months?",
        "Check the last 12 months: has any other vendor been receiving customer DOB data?",
    ],
}


# ── A "smart" mock planner LLM: answers from the spec it is shown, like a real model would ─

PLANNER_ANSWERS = {
    "exposure": ["kg.dependencies", "evidence.transfers.scan", "risk.analyze", "risk.taxonomy.classify"],
    "obligations": ["evidence.contract.review", "evidence.assessment.read", "policy.check",
                    "regulatory.notification.assess"],
    "controls": ["evidence.assessment.read", "policy.check"],
    "subcontracting": ["evidence.contract.review"],
    "notification_terms": ["evidence.contract.review"],
    "record_count": ["exposure.count"],
    "data_recipients": ["evidence.transfers.scan"],
}


def planner_responder(messages, schema):
    import json as _json
    if "narrative" in schema.get("properties", {}):
        facts = _json.loads(messages[-1]["content"])
        return {"narrative": f"{len(facts['findings'])} findings, {len(facts['contradictions'])} contradictions."}
    if "requested_outputs" in _json.dumps(schema) and "capabilities" not in schema.get("properties", {}):
        return {"requested_outputs": []}
    spec = _json.loads(messages[-1]["content"])["spec"]
    caps = {c for o in spec["requested_outputs"] for c in PLANNER_ANSWERS.get(o, [])}
    # a real model sometimes adds noise: an invented ID and the post-stage
    return {"capabilities": sorted(caps) + ["made.up.capability", "evidence.challenge"],
            "rationale": "chosen for " + ", ".join(spec["requested_outputs"])}


def MockLLMPlanner():
    from swarm.orchestrator.llm import MockLLM
    return MockLLM(planner_responder)


# ── Fixtures ────────────────────────────────────────────────────────────────
# Kept here, not in a conftest.py: under --import-mode=importlib, a conftest under code/ registers the repo's
# code/ folder as a package named `code`, which hides the stdlib `code` module that pytest's pdb needs (a direct
# `pytest code/test/orchestrator` run crashed on Python 3.13; issue #5 follow-up). Each test file imports the
# fixtures it uses, plus the ones those depend on.

@pytest.fixture
def world():
    return World()


@pytest.fixture
def market(world):
    return FakeMarketplace(world)


@pytest.fixture
def audit():
    return FakeAudit()


@pytest.fixture
def gateway(world):
    return FakeGateway(world)


@pytest.fixture
def host(world):
    return FakeHost(world)


@pytest.fixture
def make_orch(market, audit, host, gateway):
    """make_orch(llm=..., **config) -> Orchestrator wired to the fakes."""
    from swarm.orchestrator import Orchestrator, OrchestratorConfig, OrchestratorDeps

    def _make(llm="mock", **cfg):
        deps = OrchestratorDeps(marketplace=market, audit=audit, host=host, gateway=gateway, cards=make_card,
                                llm=MockLLMPlanner() if llm == "mock" else llm, entity_index=ENTITY_INDEX)
        cfg.setdefault("approval_timeout_s", 1.0)
        return Orchestrator(deps, OrchestratorConfig(**cfg))
    return _make
