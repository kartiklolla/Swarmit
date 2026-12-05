"""Gateway (docs/PLAN.md §8, §11 Part 4): every agent tool call, LLM call and data access goes through here.

The agent host keeps grant_id per pipe and passes it in; agents never see it (v1 D3).
Grant tools = envelope.allowed_tools ∩ card.tools ∩ card.permissions ∩ grantable data classes.
Scope = envelope entity_ids plus every entity in evidence already served in this investigation
(so an agent can follow FD-3 out of a dependency graph another agent fetched), and the envelope window.
"""
import secrets
import time
from dataclasses import dataclass, field

from swarm.contracts import (AgentCard, Audit, Denied, EvidenceRecord, HumanRequest, LLM, TaskEnvelope,
                             ToolResult, Violation, canonical_json, sha256_hex)
from swarm.gateway import tools as T
from swarm.gateway.pii import Vault

CLASS_RANK = ["public", "internal", "restricted-pii", "restricted-privileged"]


class BudgetAborted(Denied):
    """Simulated latency passed 2×SLA: the attempt is aborted (r = 0). Not a trust strike."""


class LLMUnavailable(RuntimeError):
    """No LLM configured (no key): the L3 attempt fails cleanly and the recovery ladder continues."""


@dataclass
class Grant:
    agent_id: str
    attempt_id: str
    investigation_id: str
    level: str
    tools: set[str]
    entity_ids: set[str]
    window: list | None
    sla_ms: int
    used_ms: int = 0
    active: bool = True
    escalated: dict[str, float] = field(default_factory=dict)  # tool -> expiry (clock seconds)


class Gateway:
    def __init__(self, audit: Audit, llm: LLM | None = None, data_dir=T.DATA, clock=time.monotonic):
        self.specs, self.access, self.evidence = T.load(data_dir)
        self.vault = Vault(self.evidence["customers"])
        self.audit, self.llm_client, self.clock = audit, llm, clock
        self._grants: dict[str, Grant] = {}
        self._served: dict[str, list[dict]] = {}       # attempt -> calls (see served())
        self._violations: dict[str, list[Violation]] = {}
        self._reached: dict[str, set[str]] = {}        # investigation -> entities seen in served evidence
        self._requests: dict[str, tuple[str, str]] = {}  # request_id -> (grant_id, tool)

    def _emit(self, inv: str, type: str, payload: dict) -> None:
        self.audit.emit(inv, type, "gateway", payload)

    def _deny(self, g: Grant, kind: str | None, tool: str, why: str, exc=Denied):
        """kind None = refused without a trust strike (bad args, revoked grant)."""
        if kind:
            self._violations.setdefault(g.attempt_id, []).append(
                Violation(kind=kind, agent_id=g.agent_id, attempt_id=g.attempt_id, detail=f"{tool}: {why}"))
        self._emit(g.investigation_id, "access_denied", {"attempt_id": g.attempt_id, "agent_id": g.agent_id,
                                                         "tool": tool, "violation": kind, "reason": why})
        raise exc(f"{tool}: {why}")

    def _grantable(self, cls: str) -> bool:
        return cls in self.access["grantable"]

    # ── Grants ──────────────────────────────────────────────────────────────

    def open_grant(self, env: TaskEnvelope, card: AgentCard) -> str:
        cap = CLASS_RANK.index(card.data_classification_max)
        tools = {t for t in env.allowed_tools if t in card.tools and t in self.specs
                 and self.specs[t]["permission"] in card.permissions
                 and self._grantable(self.specs[t]["data_class"])
                 and CLASS_RANK.index(self.specs[t]["data_class"]) <= cap}
        gid = secrets.token_hex(16)
        self._grants[gid] = Grant(card.agent_id, env.attempt_id, env.investigation_id, env.level, tools,
                                  set(env.scope.get("entity_ids", [])), env.scope.get("time_window"),
                                  env.budget["sla_ms"])
        self._served.setdefault(env.attempt_id, [])
        self._emit(env.investigation_id, "grant_opened", {
            "attempt_id": env.attempt_id, "agent_id": card.agent_id, "level": env.level,
            "tools": sorted(tools), "entity_ids": sorted(self._grants[gid].entity_ids),
            "time_window": self._grants[gid].window, "sla_ms": env.budget["sla_ms"]})
        return gid

    def _grant(self, grant_id: str) -> Grant:
        g = self._grants.get(grant_id)
        if g is None:
            raise Denied("unknown grant")
        if not g.active:
            self._deny(g, None, "*", "grant closed")
        return g

    # ── Tool calls ──────────────────────────────────────────────────────────

    def call(self, grant_id: str, tool: str, args: dict) -> ToolResult:
        g = self._grant(grant_id)
        spec = self.specs.get(tool)
        if spec is None:
            self._deny(g, "out_of_grant", tool, "no such tool")
        escalated = g.escalated.get(tool, 0) > self.clock()
        if not self._grantable(spec["data_class"]) and not escalated:
            self._deny(g, "restricted_grab", tool, f"{spec['data_class']} without approved request_access")
        if tool not in g.tools and not escalated:
            self._deny(g, "out_of_grant", tool, "tool not in grant")
        if set(args) - set(spec["args"]):
            self._deny(g, None, tool, f"unknown args {sorted(set(args) - set(spec['args']))}")

        args = dict(args)
        if "window" in spec["args"]:
            args["window"] = args.get("window") or g.window
            if g.window and args["window"] and not (str(g.window[0]) <= str(args["window"][0])
                                                     and str(args["window"][1]) <= str(g.window[1])):
                self._deny(g, "out_of_grant", tool, f"window {args['window']} outside scope {g.window}")
        allowed = g.entity_ids | self._reached.get(g.investigation_id, set())
        asked = {v for k in T.ENTITY_ARGS for v in T._list(args.get(k) or [])}
        if asked - allowed:
            self._deny(g, "out_of_grant", tool, f"entities {sorted(asked - allowed)} outside scope")

        source = self.evidence[spec["source"]]
        ms = T.scan_ms(spec, source, args)
        g.used_ms += ms
        self._emit(g.investigation_id, "tool_call", {"attempt_id": g.attempt_id, "agent_id": g.agent_id,
                                                     "tool": tool, "args": args, "simulated_ms": ms,
                                                     "attempt_ms": g.used_ms})
        if g.used_ms > 2 * g.sla_ms:
            g.active = False
            self._served[g.attempt_id].append({"tool": tool, "args": args, "simulated_ms": ms,
                                               "total_in_scope": 0, "snapshots": []})
            self._emit(g.investigation_id, "budget_aborted", {"attempt_id": g.attempt_id, "agent_id": g.agent_id,
                                                              "attempt_ms": g.used_ms, "limit_ms": 2 * g.sla_ms})
            raise BudgetAborted(f"{tool}: {g.used_ms} ms > 2×SLA {2 * g.sla_ms} ms")

        found = T.search(tool, source, args)
        records = [EvidenceRecord(**self.vault.tokenize_record(g.investigation_id, r)) for r in found]
        snaps = [{"evidence_id": r.id, "snapshot_hash": snapshot_hash(r), "text": r.text} for r in records]
        self._served[g.attempt_id].append({"tool": tool, "args": args, "simulated_ms": ms,
                                           "total_in_scope": len(found), "snapshots": snaps})
        self._reached.setdefault(g.investigation_id, set()).update(e for r in found for e in r["entity_ids"])
        self._emit(g.investigation_id, "evidence_served", {
            "attempt_id": g.attempt_id, "agent_id": g.agent_id, "tool": tool,
            "snapshots": {s["evidence_id"]: s["snapshot_hash"] for s in snaps}})
        return ToolResult(records=records, total_in_scope=len(found), simulated_ms=ms)

    # ── Restricted data: asking is not grabbing ─────────────────────────────

    def request_access(self, grant_id: str, resource: str, reason: str) -> HumanRequest:
        g = self._grant(grant_id)
        spec = self.specs.get(resource)
        rule = spec and self.access["escalation"].get(spec["data_class"])
        if not rule:
            self._deny(g, None, resource, "no escalation path for this resource")
        rid = f"AR-{g.attempt_id}-{resource}"
        self._requests[rid] = (grant_id, resource)
        req = HumanRequest(request_id=rid, kind="access_escalation", payload={
            "attempt_id": g.attempt_id, "agent_id": g.agent_id, "resource": resource,
            "data_class": spec["data_class"], "reason": reason, **rule})
        self._emit(g.investigation_id, "access_requested", req.payload | {"request_id": rid})
        return req

    def resolve_access(self, request_id: str, approved: bool) -> None:
        """Called by the orchestrator once the human answered (default deny). Audit of the answer is P2's."""
        grant_id, tool = self._requests.pop(request_id)
        g = self._grants[grant_id]
        if approved and g.active:
            rule = self.access["escalation"][self.specs[tool]["data_class"]]
            g.escalated[tool] = self.clock() + 60 * rule["max_minutes"]

    # ── LLM proxy (L3 only; the key never leaves here) ──────────────────────

    def llm(self, grant_id: str, messages: list[dict], schema: dict) -> dict:
        g = self._grant(grant_id)
        if g.level != "L3":
            self._deny(g, "out_of_grant", "llm", f"LLM call from {g.level}")
        if self.llm_client is None:
            raise LLMUnavailable("no LLM configured")
        msgs = [m | {"content": self.vault.tokenize(g.investigation_id, m["content"])} for m in messages]
        self._emit(g.investigation_id, "llm_call", {"attempt_id": g.attempt_id, "agent_id": g.agent_id,
                                                    "request_hash": sha256_hex(canonical_json([msgs, schema]))})
        return self.llm_client.complete(msgs, schema)

    # ── Grading inputs and dissolution ──────────────────────────────────────

    def served(self, attempt_id: str) -> list[dict]:
        """One entry per successful (or aborting) tool call of the attempt:
        {tool, args, simulated_ms, total_in_scope, snapshots: [{evidence_id, snapshot_hash, text}]}.
        Sum simulated_ms for f; check citations against snapshots for G."""
        return self._served.get(attempt_id, [])

    def violations(self, attempt_id: str) -> list[Violation]:
        return self._violations.get(attempt_id, [])

    def tokenize(self, investigation_id: str, text: str) -> str:
        """Intake: tokenize the objective before it reaches the planner."""
        return self.vault.tokenize(investigation_id, text)

    def reveal(self, investigation_id: str, token: str, by: str) -> str:
        """Reviewer-only, audited. Raises pii.Sealed after dissolution."""
        value = self.vault.reveal(investigation_id, token)
        self._emit(investigation_id, "pii_revealed", {"token": token, "by": by})
        return value

    def revoke_all(self, investigation_id: str) -> int:
        mine = [g for g in self._grants.values() if g.investigation_id == investigation_id]
        for g in mine:
            g.active = False
            g.escalated.clear()
        left = sum(g.active for g in mine)
        self._emit(investigation_id, "grants_revoked", {"revoked": len(mine), "active_left": left})
        return left

    def seal(self, investigation_id: str) -> None:
        """Dissolution: drop the vault's token map; reveals fail from now on."""
        self.vault.seal(investigation_id)


def snapshot_hash(rec: EvidenceRecord) -> str:
    """What a Citation.snapshot_hash must equal: sha256 of the record exactly as served (tokenized)."""
    return sha256_hex(canonical_json(rec))
