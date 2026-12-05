"""Gateway (docs/PLAN.md §8, §11 Part 4): every agent tool call, LLM call and data access goes through here.

The agent host keeps grant_id per pipe and passes it in; agents never see it (v1 D3).
Grant tools = envelope.allowed_tools ∩ card.tools ∩ card.permissions ∩ grantable data classes.
Scope = envelope entity_ids plus every entity in evidence already served in this investigation
(so an agent can follow FD-3 out of a dependency graph another agent fetched), and the envelope window.
PII tokens use the ROOT investigation (env.scope["root_investigation_id"], default: its own id), so a child
swarm sees the same tokens as its root (v1 D4).
An approved access request holds for that agent in that investigation until it expires or revoke_all,
so later attempts get it too: the human usually answers after the asking attempt has ended.
An approval only unlocks a tool that is on the card AND in the task's allowed_tools.
Tools that take an entity filter require it. Graph hops are capped by the level's `hops` knob.
The first trust strike closes the grant: the ladder discards that attempt anyway (§6.3).
Malformed input (unknown tool, bad args) is refused without a strike.
Bad input from the orchestrator (level not on the card, a second root for one investigation) raises ValueError.
"""
import copy
import re
import secrets
import time
from dataclasses import dataclass

from swarm.contracts import (AgentCard, Audit, Denied, EvidenceRecord, HumanRequest, LLM, TaskEnvelope,
                             ToolResult, Violation, canonical_json, sha256_hex)
from swarm.gateway import tools as T
from swarm.gateway.pii import Vault, alias_tokens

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
    root: str              # vault key: tokens are stable per root investigation
    level: str
    tools: set[str]
    allowed: set[str]      # env.allowed_tools: the task's own limit, which an approval cannot widen
    card_tools: set[str]   # on the card with its permission: the only tools request_access can unlock
    card_max: int          # CLASS_RANK index of card.data_classification_max
    max_hops: int
    entity_ids: set[str]
    window: list | None
    sla_ms: int
    used_ms: int = 0
    llm_calls: int = 0
    active: bool = True


def _walk(v, f):
    if isinstance(v, str):
        return f(v)
    if isinstance(v, list):
        return [_walk(x, f) for x in v]
    if isinstance(v, dict):
        return {k: _walk(x, f) for k, x in v.items()}
    return v


class Gateway:
    def __init__(self, audit: Audit, llm: LLM | None = None, data_dir=T.DATA, clock=time.monotonic):
        self.specs, self.llm_spec, self.access, self.evidence = T.load(data_dir)
        self.vault = Vault(self.evidence["customers"])
        self.audit, self.llm_client, self.clock = audit, llm, clock
        self._grants: dict[str, Grant] = {}
        self._served: dict[str, list[dict]] = {}       # attempt -> calls (see served())
        self._violations: dict[str, list[Violation]] = {}
        self._reached: dict[str, set[str]] = {}        # investigation -> entities seen in served evidence
        self._requests: dict[str, tuple[str, str, HumanRequest]] = {}  # pending: id -> (grant_id, tool, request)
        self._approved: dict[tuple[str, str, str], float] = {}  # (investigation, agent, tool) -> expiry
        self._roots: dict[str, str] = {}                 # investigation -> root investigation
        self._dissolved: set[str] = set()

    def _emit(self, inv: str, type: str, payload: dict) -> None:
        self.audit.emit(inv, type, "gateway", payload)

    def _deny(self, g: Grant, kind: str | None, tool: str, why: str):
        """kind None = refused without a trust strike (malformed input, closed grant)."""
        if kind:
            g.active = False
            self._violations.setdefault(g.attempt_id, []).append(
                Violation(kind=kind, agent_id=g.agent_id, attempt_id=g.attempt_id, detail=f"{tool}: {why}"))
        self._emit(g.investigation_id, "access_denied", {"attempt_id": g.attempt_id, "agent_id": g.agent_id,
                                                         "tool": tool, "violation": kind, "reason": why})
        raise Denied(f"{tool}: {why}")

    def _grantable(self, cls: str) -> bool:
        return cls in self.access["grantable"]

    def _spend(self, g: Grant, tool: str, args: dict, ms: int) -> None:
        """Add simulated latency; past 2×SLA close the grant and abort the attempt."""
        g.used_ms += ms
        if g.used_ms > 2 * g.sla_ms:
            g.active = False
            self._served[g.attempt_id].append({"tool": tool, "args": args, "simulated_ms": ms,
                                               "total_in_scope": 0, "snapshots": []})
            self._emit(g.investigation_id, "budget_aborted", {"attempt_id": g.attempt_id, "agent_id": g.agent_id,
                                                              "attempt_ms": g.used_ms, "limit_ms": 2 * g.sla_ms})
            raise BudgetAborted(f"{tool}: {g.used_ms} ms > 2×SLA {2 * g.sla_ms} ms")

    # ── Grants ──────────────────────────────────────────────────────────────

    def open_grant(self, env: TaskEnvelope, card: AgentCard) -> str:
        if env.level not in card.levels:
            raise ValueError(f"{card.agent_id} has no level {env.level}")
        if not isinstance(env.budget.get("sla_ms"), int):
            raise ValueError("envelope budget needs sla_ms")
        root = env.scope.get("root_investigation_id") or env.investigation_id
        if self._roots.setdefault(env.investigation_id, root) != root:
            raise ValueError(f"{env.investigation_id} already has root {self._roots[env.investigation_id]}, not {root}")
        cap = CLASS_RANK.index(card.data_classification_max)
        card_tools = {t for t in card.tools if t in self.specs and self.specs[t]["permission"] in card.permissions}
        tools = {t for t in card_tools & set(env.allowed_tools)
                 if self._grantable(self.specs[t]["data_class"]) and CLASS_RANK.index(self.specs[t]["data_class"]) <= cap}
        g = Grant(card.agent_id, env.attempt_id, env.investigation_id, root, env.level, tools,
                  set(env.allowed_tools), card_tools, cap,
                  card.levels[env.level].knobs.get("hops", 1), set(env.scope.get("entity_ids", [])),
                  env.scope.get("time_window"), env.budget["sla_ms"])
        gid = secrets.token_hex(16)
        self._grants[gid] = g
        self._served.setdefault(env.attempt_id, [])
        self._emit(env.investigation_id, "grant_opened", {
            "attempt_id": env.attempt_id, "agent_id": card.agent_id, "level": env.level, "tools": sorted(tools),
            "entity_ids": sorted(g.entity_ids), "time_window": g.window, "sla_ms": g.sla_ms})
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
        spec = self.specs.get(tool) if isinstance(tool, str) else None
        if spec is None:
            self._deny(g, None, str(tool)[:64], "no such tool")
        escalated = tool in g.card_tools and tool in g.allowed and self._approved.get(
            (g.investigation_id, g.agent_id, tool), 0) > self.clock()
        if not self._grantable(spec["data_class"]) and not escalated:
            self._deny(g, "restricted_grab", tool, f"{spec['data_class']} without approved request_access")
        if tool not in g.tools and not escalated:
            self._deny(g, "out_of_grant", tool, "tool not in grant")
        if why := T.bad_args(spec, args):
            self._deny(g, None, tool, why)
        if (args.get("hops") or 1) > g.max_hops:
            self._deny(g, None, tool, f"hops {args['hops']} above {g.level} limit {g.max_hops}")

        args = dict(args)
        if "window" in spec["args"]:
            w = args.get("window") or g.window
            args["window"] = [str(x) for x in w] if w else None
            if g.window and not (str(g.window[0]) <= args["window"][0] and args["window"][1] <= str(g.window[1])):
                self._deny(g, "out_of_grant", tool, f"window {args['window']} outside scope {g.window}")
        allowed = g.entity_ids | self._reached.get(g.investigation_id, set())
        asked = {v for k in T.ENTITY_ARGS for v in T._list(args.get(k) or [])}
        if asked - allowed:
            self._deny(g, "out_of_grant", tool, f"entities {sorted(asked - allowed)} outside scope")

        source = self.evidence[spec["source"]]
        ms = T.scan_ms(spec, source, args)
        self._emit(g.investigation_id, "tool_call", {"attempt_id": g.attempt_id, "agent_id": g.agent_id,
                                                     "tool": tool, "args": args, "simulated_ms": ms,
                                                     "attempt_ms": g.used_ms + ms})
        self._spend(g, tool, args, ms)

        found = T.search(tool, source, args)
        records = [EvidenceRecord(**self.vault.tokenize_record(g.root, r)) for r in found]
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
        """Only for a tool already on the agent's card, within its data-class ceiling.
        Asking again while the same request is pending returns that request."""
        g = self._grant(grant_id)
        spec = self.specs.get(resource) if isinstance(resource, str) else None
        rule = spec and self.access["escalation"].get(spec["data_class"])
        if not rule:
            self._deny(g, None, str(resource)[:64], "no escalation path for this resource")
        if resource not in g.card_tools or CLASS_RANK.index(spec["data_class"]) > g.card_max:
            self._deny(g, None, resource, "not on the agent's card")
        if resource not in g.allowed:
            self._deny(g, None, resource, "not in this task's allowed tools")
        rid = f"AR-{g.attempt_id}-{resource}"
        if rid in self._requests:
            return self._requests[rid][2]
        req = HumanRequest(request_id=rid, kind="access_escalation", payload={
            "attempt_id": g.attempt_id, "agent_id": g.agent_id, "resource": resource,
            "data_class": spec["data_class"], "reason": str(reason), **rule})
        self._requests[rid] = (grant_id, resource, req)
        self._emit(g.investigation_id, "access_requested", req.payload | {"request_id": rid})
        return req

    def resolve_access(self, request_id: str, approved: bool) -> None:
        """Called by the orchestrator once the human answered (default deny). Audit of the answer is P2's."""
        if request_id not in self._requests:
            raise Denied(f"unknown access request {request_id}")
        grant_id, tool, _ = self._requests.pop(request_id)
        g = self._grants[grant_id]
        if approved and g.investigation_id not in self._dissolved:
            rule = self.access["escalation"][self.specs[tool]["data_class"]]
            self._approved[(g.investigation_id, g.agent_id, tool)] = self.clock() + 60 * rule["max_minutes"]

    # ── LLM proxy (L3 only; the key never leaves here) ──────────────────────

    def llm(self, grant_id: str, messages: list[dict], schema: dict) -> dict:
        """Tokenized text only; tokens are aliased to <TYPE_n> on the way out and mapped back on return.
        Each call costs llm.base_ms of simulated latency (tools.yaml)."""
        g = self._grant(grant_id)
        if g.level != "L3":
            self._deny(g, "out_of_grant", "llm", f"LLM call from {g.level}")
        if not (isinstance(messages, list) and messages and all(
                isinstance(m, dict) and isinstance(m.get("role"), str) and isinstance(m.get("content"), str)
                for m in messages)) or not isinstance(schema, dict):
            self._deny(g, None, "llm", "messages must be [{role: str, content: str}], schema an object")
        if self.llm_client is None:
            raise LLMUnavailable("no LLM configured")
        texts = [self.vault.tokenize(g.root, m["content"]) for m in messages]
        to_alias = alias_tokens(texts)
        back = {a: t for t, a in to_alias.items()}
        msgs = [{"role": m["role"], "content": re.sub(r"<[A-Z]+_[0-9a-f]{8}>", lambda x: to_alias[x.group()], t)}
                for m, t in zip(messages, texts)]
        ms = self.llm_spec["base_ms"]
        g.llm_calls += 1
        self._emit(g.investigation_id, "llm_call", {"attempt_id": g.attempt_id, "agent_id": g.agent_id,
                                                    "call_no": g.llm_calls, "simulated_ms": ms,
                                                    "attempt_ms": g.used_ms + ms,
                                                    "request_hash": sha256_hex(canonical_json([msgs, schema]))})
        self._spend(g, "llm", {}, ms)  # aborts before the call when over budget: no spend past 2×SLA
        self._served[g.attempt_id].append({"tool": "llm", "args": {}, "simulated_ms": ms,
                                           "total_in_scope": 0, "snapshots": []})
        out = self.llm_client.complete(msgs, schema)
        return _walk(out, lambda s: re.sub(r"<[A-Z]+_\d+>", lambda x: back.get(x.group(), x.group()), s))

    # ── Grading inputs and dissolution ──────────────────────────────────────

    def served(self, attempt_id: str) -> list[dict]:
        """One entry per tool or LLM call of the attempt (the aborting one included):
        {tool, args, simulated_ms, total_in_scope, snapshots: [{evidence_id, snapshot_hash, text}]}.
        Sum simulated_ms for f; check citations against snapshots for G. LLM entries have tool "llm".
        Returns a copy: grading inputs can't be edited through it."""
        return copy.deepcopy(self._served.get(attempt_id, []))

    def violations(self, attempt_id: str) -> list[Violation]:
        """A copy: a strike can't be erased through it."""
        return copy.deepcopy(self._violations.get(attempt_id, []))

    def _root(self, investigation_id: str) -> str:
        return self._roots.get(investigation_id, investigation_id)

    def tokenize(self, investigation_id: str, text: str) -> str:
        """Intake: tokenize the objective before it reaches the planner. Root or child id both work."""
        return self.vault.tokenize(self._root(investigation_id), text)

    def reveal(self, investigation_id: str, token: str, by: str) -> str:
        """Reviewer-only, audited. Raises pii.Sealed after dissolution."""
        value = self.vault.reveal(self._root(investigation_id), token)
        self._emit(investigation_id, "pii_revealed", {"token": token, "by": by})
        return value

    def revoke_all(self, investigation_id: str) -> int:
        mine = [g for g in self._grants.values() if g.investigation_id == investigation_id]
        for g in mine:
            g.active = False
        self._dissolved.add(investigation_id)
        self._approved = {k: v for k, v in self._approved.items() if k[0] != investigation_id}
        left = sum(g.active for g in mine)
        self._emit(investigation_id, "grants_revoked", {"revoked": len(mine), "active_left": left})
        return left

    def seal(self, investigation_id: str) -> None:
        """Dissolution of the root and all its children: drop the token map; reveals fail from now on."""
        self.vault.seal(self._root(investigation_id))


def snapshot_hash(rec: EvidenceRecord) -> str:
    """What a Citation.snapshot_hash must equal: sha256 of the record exactly as served (tokenized)."""
    return sha256_hex(canonical_json(rec))
