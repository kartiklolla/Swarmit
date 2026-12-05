"""What the orchestrator is plugged into (injected, so tests use fakes and app.py wires the real parts)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from swarm.contracts import LLM, AgentCard, AgentHost, Audit, Gateway, Marketplace
from swarm.orchestrator import vocab


@dataclass
class OrchestratorDeps:
    marketplace: Marketplace                       # P1: catalogue, select, grade, recovery, settle
    audit: Audit                                   # P1: hash-chained event log
    host: AgentHost                                # P3: runs an agent for one task
    gateway: Gateway                               # P4: served evidence, violations, revoke
    cards: Callable[[str], AgentCard]              # agent_id -> card (no Protocol method for this yet)
    llm: LLM | None = None                         # planner + intake fallback; None = deterministic only
    entity_index: dict[str, str] = field(default_factory=dict)   # lowercased alias -> entity id (P4 data)
    tokenize: Callable[[str, str], str] | None = None            # (text, root_investigation_id) -> tokenized
    seal_vault: Callable[[str], None] | None = None              # P4 PII vault seal at dissolution
    checkpoint: Callable[[str], None] | None = None              # P1 audit checkpoint after swarm_dissolved
    discovery_entities: list[str] = field(default_factory=list)  # every vendor ID: scope for "any vendor" questions
    sources: list[dict] = field(default_factory=list)            # evidence-source catalogue for the planner


@dataclass
class OrchestratorConfig:
    approval_timeout_s: float = 120.0      # human gate; no answer in time = deny (v1 D15)
    safety_kill_s: float = 10.0            # wall-clock cap per agent attempt (v1 D8)
    safety_kill_l3_s: float = 45.0         # L3 attempts call a live LLM (client timeout 30 s)
    approvers: frozenset[str] | None = None  # who may approve requests / review; None = anyone but the requester
    max_attempts: int = vocab.MAX_ATTEMPTS
    max_depth: int = vocab.MAX_DEPTH
    max_nodes: int = vocab.MAX_NODES
    max_dirty_reruns: int = vocab.MAX_DIRTY_RERUNS
    pass_q: float = vocab.PASS_Q
    budget_cost: int = 100                 # total listing cost one investigation may spend
    max_records: int = 10_000
    min_level: str = "L1"
    domain: str = vocab.DEFAULT_DOMAIN
    asof: str = vocab.DEFAULT_ASOF
    narrative: bool = True                 # ask the LLM for a summary, labelled "unvalidated"
