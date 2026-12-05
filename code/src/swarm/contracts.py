"""Shared contracts for all four parts (docs/PLAN.md §10).

Frozen: change only through a small PR all four owners see. Adding a field is fine; renaming needs everyone.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from typing import Literal, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import BaseModel

Level = Literal["L1", "L2", "L3"]
Listing = tuple[str, Level]  # (agent_id, level)


# ── Registry ────────────────────────────────────────────────────────────────

class LevelSpec(BaseModel):
    kind: Literal["deterministic", "llm"]  # L1, L2 deterministic; L3 llm
    cost: int
    sla_ms: int
    knobs: dict = {}  # top_k, hops, sources, self_checks


class AgentCard(BaseModel):
    agent_id: str
    vendor: str
    version: str
    code_hash: str
    capabilities: list[str]
    consumes: list[str]
    produces: list[str]
    levels: dict[Level, LevelSpec]
    tools: list[str]
    permissions: list[str]
    data_classification_max: str
    domains: list[str]
    example_tasks: list[str]
    limitations: list[str]
    health: str


class Capability(BaseModel):
    id: str
    description: str
    consumes: list[str]
    produces: list[str]


# ── Delegation and results ──────────────────────────────────────────────────

class TaskEnvelope(BaseModel):
    task_id: str
    attempt_id: str
    investigation_id: str
    capability: str
    level: Level
    objective: str
    inputs: dict[str, list[dict]]  # type -> artifacts
    allowed_tools: list[str]
    scope: dict  # entity_ids, time_window
    output_type: str
    budget: dict  # sla_ms, max_records, cost
    parent_task_id: str | None = None
    depth: int = 0


class Citation(BaseModel):
    evidence_id: str
    snapshot_hash: str
    quote: str


class Claim(BaseModel):
    claim_id: str
    subject: str
    predicate: str
    polarity: Literal["supports", "refutes"]
    value: str | None = None
    event_time: str | None = None
    statement: str
    citations: list[Citation]
    derived_from: list[str] = []


class AgentResult(BaseModel):
    status: Literal["done", "failed", "partial"]
    claims: list[Claim]
    artifacts: dict[str, list[dict]]  # produced type -> items, e.g. "vendor_ref"
    coverage: dict  # {"accounted": int, "in_scope": int}
    signature: str = ""  # Ed25519 over canonical_json(result without signature)


# ── Evidence and tools ──────────────────────────────────────────────────────

class EvidenceRecord(BaseModel):
    id: str
    source: str
    ts: str | None = None
    entity_ids: list[str]
    text: str
    classification: str
    fields: dict = {}


class ToolResult(BaseModel):
    records: list[EvidenceRecord]
    total_in_scope: int
    simulated_ms: int


# ── Grading, selection, recovery ────────────────────────────────────────────

class Grade(BaseModel):
    S: float
    G: float
    C: float
    f: float
    q: float
    r: float
    reasons: list[str] = []


class Violation(BaseModel):
    kind: Literal["out_of_grant", "restricted_grab", "fabricated_citation"]
    agent_id: str
    attempt_id: str
    detail: str


class Candidate(BaseModel):
    agent_id: str
    level: Level
    score: int | None = None
    rejected_because: str | None = None


class DecisionRecord(BaseModel):
    capability: str
    candidates: list[Candidate]
    chosen: Listing | None  # None => capability gap
    rule: str


class RecoveryAction(BaseModel):
    kind: Literal["upgrade", "swap", "retry", "gap"]
    target: Listing | None
    needs_human: bool
    reason: str


class HumanRequest(BaseModel):
    request_id: str
    kind: Literal["upgrade_approval", "access_escalation", "final_review"]
    payload: dict
    default: Literal["deny"] = "deny"


# ── Audit event catalogue (docs/PLAN.md §10.4) ──────────────────────────────

EventType = Literal[
    # Part 2 orchestrator
    "investigation_created", "objective_parsed", "plan_proposed", "plan_validated", "capability_gap",
    "swarm_state_changed", "task_delegated", "result_received", "artifact_posted", "need_detected",
    "agent_released", "human_request_opened", "human_request_answered", "claim_challenged",
    "contradiction_found", "insight_assembled", "review_decision", "child_swarm_created", "swarm_dissolved",
    # Part 1 marketplace
    "candidates_considered", "candidate_rejected", "agent_selected", "result_graded", "recovery_decided",
    "score_changed", "agent_quarantined", "agent_reinstated", "audit_checkpoint",
    # Part 4 gateway
    "grant_opened", "tool_call", "evidence_served", "access_denied", "access_requested", "llm_call",
    "budget_aborted", "pii_revealed", "grants_revoked",
    # Part 3 agent host
    "agent_spawned", "agent_killed",
]

# What the audit trail must show (PS R11 + Challenge Overview "Auditability") -> events that prove it.
AUDIT_COVERAGE: dict[str, list[str]] = {
    "discovery": ["plan_proposed", "candidates_considered"],
    "selection_and_rejection": ["agent_selected", "candidate_rejected"],
    "delegation": ["task_delegated", "need_detected"],
    "data_and_tool_use": ["grant_opened", "tool_call", "access_denied", "llm_call"],
    "evidence": ["evidence_served"],
    "results_returned": ["result_received", "result_graded"],
    "disagreements": ["claim_challenged", "contradiction_found"],
    "final_assembly": ["insight_assembled"],
    "reviewer_actions": ["review_decision", "human_request_answered"],
    "dissolution": ["grants_revoked", "swarm_dissolved"],
}


class Event(BaseModel):
    seq: int
    investigation_id: str
    type: EventType
    actor: str
    payload: dict
    prev_hash: str
    hash: str
    ts: str = ""  # UTC time the ledger appended it (ISO 8601); hashed with the body


class Denied(Exception):
    """Raised by Gateway.call when ABAC, grant, scope or data class blocks a call."""


# ── Interfaces: each part implements one, fakes the others in its own tests ─

class Marketplace(Protocol):  # Part 1
    def capabilities(self) -> list[Capability]: ...
    def select(self, capability: str, ctx: dict) -> DecisionRecord: ...
    def grade(self, env: TaskEnvelope, res: AgentResult, served: list[dict]) -> Grade: ...
    def on_failure(self, listing: Listing, grade: Grade | None,
                   violations: list[Violation], history: list) -> RecoveryAction: ...
    def settle(self, investigation_id: str, outcomes: list) -> list[dict]: ...  # score changes
    def quarantine(self, agent_id: str, reason: str) -> None: ...


class Audit(Protocol):  # Part 1
    def emit(self, investigation_id: str, type: EventType, actor: str, payload: dict) -> Event: ...
    def verify(self, investigation_id: str) -> bool: ...


class Orchestrator(Protocol):  # Part 2
    async def investigate(self, objective: str, requester: str) -> str: ...  # investigation_id
    async def answer(self, request_id: str, decision: str, by: str) -> None: ...
    async def review(self, investigation_id: str, decision: str, by: str, note: str) -> None: ...


class LLM(Protocol):  # Part 2
    def complete(self, messages: list[dict], schema: dict) -> dict: ...


class Gateway(Protocol):  # Part 4
    def open_grant(self, env: TaskEnvelope, card: AgentCard) -> str: ...
    def call(self, grant_id: str, tool: str, args: dict) -> ToolResult: ...  # raises Denied
    def llm(self, grant_id: str, messages: list[dict], schema: dict) -> dict: ...  # L3 only
    def request_access(self, grant_id: str, resource: str, reason: str) -> HumanRequest: ...
    def served(self, attempt_id: str) -> list[dict]: ...  # snapshots for grading
    def violations(self, attempt_id: str) -> list[Violation]: ...
    def revoke_all(self, investigation_id: str) -> int: ...  # active grants left (must be 0)


class AgentHost(Protocol):  # Part 3
    async def run(self, card: AgentCard, env: TaskEnvelope, gateway: Gateway) -> AgentResult: ...


# ── Shared helpers (one implementation so hashes and signatures agree) ──────

def _canon(v):
    if isinstance(v, BaseModel):
        return _canon(v.model_dump(mode="json"))
    if isinstance(v, float):
        return round(v, 4)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): _canon(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_canon(x) for x in v]
    return v


def canonical_json(obj) -> bytes:
    """Stable bytes for hashing/signing: sorted keys, compact, floats rounded to 4 dp (v1 D11)."""
    return json.dumps(_canon(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_hex(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def normalize_quote(text: str) -> str:
    """Case, whitespace and punctuation folded; PII tokens like <CUST_ab12cd34> survive (v1 A6, D9)."""
    return re.sub(r"[^\w<>]+", " ", text.lower()).strip()


def quote_matches(quote: str, snapshot_text: str) -> bool:
    q = normalize_quote(quote)
    return bool(q) and q in normalize_quote(snapshot_text)


def sign_result(key: Ed25519PrivateKey, res: AgentResult) -> str:
    return key.sign(canonical_json(res.model_copy(update={"signature": ""}))).hex()


def verify_result(public_key: bytes, res: AgentResult) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            bytes.fromhex(res.signature), canonical_json(res.model_copy(update={"signature": ""})))
        return True
    except (InvalidSignature, ValueError):
        return False
