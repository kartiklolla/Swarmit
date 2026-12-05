"""P2-internal data shapes. Shared shapes (TaskEnvelope, AgentResult, ...) stay in swarm.contracts."""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, field_validator

from swarm.contracts import canonical_json, sha256_hex


# ── Understanding the question ──────────────────────────────────────────────

class ObjectiveSpec(BaseModel):
    """What the user asked, in canonical form. Two wordings of one question give the same spec (PLAN §7.3)."""
    objective_type: Literal["investigation", "discovery"]
    entity_ids: list[str]
    time_window: dict  # {"start": iso date, "end": iso date, "days": int}
    requested_outputs: list[str]  # closed list, see vocab.OUTPUTS

    @field_validator("entity_ids", "requested_outputs")
    @classmethod
    def _sorted_unique(cls, v: list[str]) -> list[str]:
        return sorted(set(v))

    def key(self, catalogue_version: str) -> str:
        """Plan-cache key: meaning + catalogue, never wording."""
        return sha256_hex(canonical_json(self) + catalogue_version.encode())


# ── The plan ────────────────────────────────────────────────────────────────

class PlanNode(BaseModel):
    capability: str
    consumes: list[str]
    produces: list[str]
    origin: Literal["proposed", "required", "prerequisite", "runtime", "post_stage"]
    depth: int = 0
    parent_task_id: str | None = None
    delegated_by: str | None = None  # agent whose artifact triggered a runtime recruitment (D6)


class Plan(BaseModel):
    spec_key: str
    capabilities: list[str]          # sorted, excludes post-stages
    nodes: list[PlanNode]            # includes the post-stage (challenge)
    required_types: list[str]
    gaps: list[dict]                 # [{"type", "needed_by", "reason"}]
    source: Literal["llm", "cache", "fallback"]
    goal_type: str = ""              # v1 D5: investigation -> risk_insight, discovery -> coverage_map
    rationale: str = ""
    rejected_ids: list[str] = []     # LLM proposals that are not real capability IDs


# ── States ──────────────────────────────────────────────────────────────────

class SwarmState(str, Enum):
    FORMING = "FORMING"
    ACTIVE = "ACTIVE"
    AWAITING_HUMAN = "AWAITING_HUMAN"
    CONSOLIDATING = "CONSOLIDATING"
    IN_REVIEW = "IN_REVIEW"
    DISSOLVED = "DISSOLVED"
    HALTED = "HALTED"


S = SwarmState
TRANSITIONS: dict[SwarmState, set[SwarmState]] = {
    S.FORMING: {S.ACTIVE, S.HALTED},
    S.ACTIVE: {S.AWAITING_HUMAN, S.CONSOLIDATING, S.HALTED},
    S.AWAITING_HUMAN: {S.ACTIVE, S.HALTED},
    S.CONSOLIDATING: {S.IN_REVIEW, S.HALTED},
    S.IN_REVIEW: {S.DISSOLVED, S.HALTED},
    S.HALTED: {S.DISSOLVED},
    S.DISSOLVED: set(),
}


class IllegalTransition(Exception):
    pass


def check_transition(old: SwarmState, new: SwarmState) -> None:
    if new not in TRANSITIONS[old]:
        raise IllegalTransition(f"{old.value} -> {new.value}")


class NodeState(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_HUMAN = "WAITING_HUMAN"
    DONE = "DONE"
    GAP = "GAP"
    FAILED = "FAILED"


TERMINAL_NODE_STATES = {NodeState.DONE, NodeState.GAP, NodeState.FAILED}


# ── The report ──────────────────────────────────────────────────────────────

class RiskInsight(BaseModel):
    """Built by a template from validated claims (PLAN §4.7). Every field is deterministic."""
    investigation_id: str
    objective: str                   # tokenized
    spec: ObjectiveSpec
    swarm: list[dict]                # [{capability, agent_id, level, origin}]
    findings: list[dict]             # validated claims with citations
    hypotheses: list[dict]
    contradictions: list[dict]
    unsupported: list[dict]
    gaps: list[dict]
    open_questions: list[str]
    confidence: float
    confidence_formula: str
    decision_hash: str
    narrative: str | None = None
    narrative_label: str = "unvalidated"

    def content_hash(self) -> str:
        return sha256_hex(canonical_json(self.model_dump(exclude={"investigation_id"})))
