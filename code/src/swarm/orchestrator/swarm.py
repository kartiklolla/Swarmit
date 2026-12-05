"""Swarm manager (PLAN §4.3–4.9): runs one investigation from FORMING to DISSOLVED.

    FORMING        intake + plan, nodes created, seed artifacts posted
    ACTIVE         ready-queue: a node runs once every planned producer of what it consumes has finished
      (AWAITING_HUMAN when every running node is waiting for a human)
    CONSOLIDATING  Challenge post-stage, then the insight is assembled
    IN_REVIEW      a final_review request is open; a human approves / rejects / asks for more
    DISSOLVED      grants revoked (asserted 0), scores settled, vault sealed, audit verified
    HALTED         something unrecoverable; the swarm then tears itself down (revoke, settle, seal) if it can,
                   and stays HALTED only if grants could not be revoked

Each node (one capability) loops: select -> delegate -> grade -> pass, or ask Marketplace.on_failure what
to do (swap / retry / upgrade-with-human-approval / gap).
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Callable

from swarm.contracts import (LLM, AgentCard, AgentResult, Capability, Denied, DecisionRecord, Grade, HumanRequest,
                             Listing, RecoveryAction, TaskEnvelope, Violation, canonical_json, sha256_hex)
from swarm.orchestrator import consolidator, vocab
from swarm.orchestrator.blackboard import Blackboard
from swarm.orchestrator.deps import OrchestratorConfig, OrchestratorDeps
from swarm.orchestrator.intake import parse_objective
from swarm.orchestrator.llm import llm_available
from swarm.orchestrator.models import (TERMINAL_NODE_STATES, NodeState, ObjectiveSpec, Plan, PlanNode, RiskInsight,
                                       SwarmState, check_transition)
from swarm.orchestrator.planner import Planner, is_wildcard

FINISHED = (SwarmState.DISSOLVED, SwarmState.HALTED)
# P3's Challenge says upheld / contested / refuted / unsupported; "supported" kept for older challengers.
VERDICTS = ("upheld", "supported", "contested", "refuted", "unsupported")


class ReviewError(Exception):
    pass


@dataclass
class NodeRun:
    node: PlanNode
    task_id: str
    state: NodeState = NodeState.PENDING
    history: list[dict] = field(default_factory=list)   # on_failure history (see HANDOFF.md)
    chain: list[Listing] = field(default_factory=list)  # every listing tried, in order
    decision: DecisionRecord | None = None
    final: Listing | None = None
    reason: str = ""
    attempts: int = 0      # counts toward max_attempts; reset by a dirty re-run
    seq: int = 0           # attempt-id counter; never reset, so attempt ids stay unique
    dirty_reruns: int = 0
    stale: bool = False    # a new input arrived while this node was running: re-run once it finishes
    rerun_pending: bool = False  # re-running; the earlier answer stays on the blackboard until the re-run succeeds
    partial: tuple | None = None  # (q, result, listing, outcome) of the best failed attempt with no trust strike

    @property
    def capability(self) -> str:
        return self.node.capability

    @property
    def is_post_stage(self) -> bool:
        return self.node.origin == "post_stage"


def passes(grade: Grade | None, pass_q: float) -> bool:
    return grade is not None and grade.q >= pass_q and grade.f >= 1.0


def attempt_order(o: dict) -> tuple[str, int]:
    """Outcomes sorted by task then attempt number: completion order never leaks into hashes."""
    task, _, n = o["attempt_id"].rpartition("#")
    return (task, int(n) if n.isdigit() else 0)


class Swarm:
    def __init__(self, investigation_id: str, objective: str, tokenized: str, requester: str,
                 deps: OrchestratorDeps, config: OrchestratorConfig, planner: Planner, *,
                 llm: LLM | None = None, root_id: str | None = None, parent_id: str | None = None,
                 family_done: Callable[[], bool] | None = None, consistency_check: bool = False):
        self.id, self.objective, self.tokenized, self.requester = investigation_id, objective, tokenized, requester
        self.consistency_check = consistency_check   # demo-1b rerun: no competence settlement (issue #13)
        self.deps, self.config, self.planner, self.llm = deps, config, planner, llm
        self.root_id, self.parent_id = root_id or investigation_id, parent_id
        self.family_done = family_done          # True when the root and all its children are finished
        self.state = SwarmState.FORMING
        self.spec: ObjectiveSpec | None = None
        self.scope_entities: list[str] = []
        self.plan: Plan | None = None
        self.catalogue: dict[str, Capability] = {}
        self.nodes: dict[str, NodeRun] = {}
        self.bb = Blackboard()
        self.outcomes: list[dict] = []
        self.verdicts: dict[str, dict] = {}
        self.cost_spent = 0
        self.requests: dict[str, asyncio.Future] = {}
        self.open_requests: dict[str, HumanRequest] = {}
        self.review_request_id: str | None = None
        self.insight: RiskInsight | None = None
        self.insight_hash: str | None = None
        self.verdict: str | None = None
        self.children: list[str] = []
        self.error: str | None = None
        self.audit_verified: bool | None = None
        self.sealed: list[str] = []
        self._hr_seq = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._running: dict[asyncio.Task, NodeRun] = {}
        self._access_tasks: set[asyncio.Task] = set()
        self._access_seen: set[str] = set()
        self._reviewed = False
        self._closing = False
        self.closed = False          # teardown finished (whatever its outcome)
        self.agent_gateway = SwarmGateway(deps.gateway, self)   # what agents see

    # ── plumbing ────────────────────────────────────────────────────────────

    def emit(self, type_: str, payload: dict, actor: str = "orchestrator"):
        return self.deps.audit.emit(self.id, type_, actor, payload)

    def set_state(self, new: SwarmState, reason: str = "") -> None:
        check_transition(self.state, new)
        old, self.state = self.state, new
        self.emit("swarm_state_changed", {"from": old.value, "to": new.value, "reason": reason})

    def main_nodes(self) -> list[NodeRun]:
        return [n for n in self.nodes.values() if not n.is_post_stage]

    # ── lifecycle ───────────────────────────────────────────────────────────

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        try:
            await self._form()
            self.set_state(SwarmState.ACTIVE, "swarm formed")
            await self._execute()
            self.set_state(SwarmState.CONSOLIDATING, "all tasks finished")
            await self._challenge()
            await self._consolidate()
            self.set_state(SwarmState.IN_REVIEW, "insight ready for human review")
            self._open_final_review()
        except Exception as e:  # noqa: BLE001 - anything unexpected halts the swarm safely
            self.error = f"{type(e).__name__}: {e}"
            await self.halt(self.error)

    async def _form(self) -> None:
        # The objective was tokenized on the event loop by Orchestrator.investigate; the thread never touches the
        # vault. LLM calls run in a thread so a slow provider never stalls other swarms.
        intake = await asyncio.to_thread(parse_objective, self.objective, self.deps.entity_index, llm=self.llm,
                                         tokenize=lambda _text: self.tokenized, asof=self.config.asof)
        self.spec = intake.spec
        ids = set(self.spec.entity_ids)
        if self.spec.objective_type == "discovery":
            ids |= set(self.deps.discovery_entities)     # "any other vendor": sweep every vendor
        self.scope_entities = sorted(ids)
        self.emit("objective_parsed", {"spec": self.spec.model_dump(), "outputs_source": intake.outputs_source,
                                       "objective": intake.tokenized_objective, "scope_entities": self.scope_entities},
                  actor="intake")
        catalogue = self.deps.marketplace.capabilities()
        self.catalogue = {c.id: c for c in catalogue}
        self.plan = await asyncio.to_thread(self.planner.plan, self.spec, intake.tokenized_objective, catalogue,
                                            self.deps.sources, cacheable=intake.outputs_source != "default")
        self.emit("plan_proposed", {"source": self.plan.source, "capabilities": self.plan.capabilities,
                                    "rationale": self.plan.rationale, "rejected_ids": self.plan.rejected_ids,
                                    "spec_key": self.plan.spec_key, "goal_type": self.plan.goal_type},
                  actor="planner")
        self.emit("plan_validated", {"capabilities": self.plan.capabilities, "required_types": self.plan.required_types,
                                     "nodes": [{"capability": n.capability, "origin": n.origin} for n in self.plan.nodes],
                                     "gaps": self.plan.gaps}, actor="planner")
        for g in self.plan.gaps:
            self.emit("capability_gap", {"stage": "plan", **g}, actor="planner")
        for node in self.plan.nodes:
            self.nodes[node.capability] = NodeRun(node=node, task_id=f"{self.id}:{node.capability}")
        self.bb.post("entity_set", [{"entity_ids": self.scope_entities}], "intake")
        self.bb.post("objective_spec", [self.spec.model_dump()], "intake")
        self.bb.post("time_window", [self.spec.time_window], "intake")

    async def _execute(self) -> None:
        while True:
            for n in self._ready():
                n.state = NodeState.RUNNING
                self._running[asyncio.create_task(self._run_node(n))] = n
            self._refresh_waiting()   # newly started tasks count as running
            if not self._running:
                break
            done, _ = await asyncio.wait(self._running, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                n = self._running.pop(t)
                if t.cancelled():
                    self._gap(n, "task cancelled", stage="execute", state=NodeState.FAILED)
                elif t.exception() is not None:
                    self._gap(n, f"orchestrator error: {t.exception()!r}", stage="execute", state=NodeState.FAILED)
            self._refresh_waiting()   # a finished task may leave only human-blocked tasks running
        for n in self.main_nodes():
            if n.state == NodeState.PENDING:
                self._gap(n, "inputs never became available", stage="execute")

    def _ready(self) -> list[NodeRun]:
        return [n for n in self.main_nodes() if n.state == NodeState.PENDING
                and all(d.state in TERMINAL_NODE_STATES for d in self._deps_of(n))]

    def _deps_of(self, n: NodeRun) -> list[NodeRun]:
        """Planned producers of anything n consumes (wildcards included: risk.analyze waits for all findings)."""
        return [m for m in self.main_nodes() if m is not n
                and any(fnmatchcase(p, pat) for p in m.node.produces for pat in n.node.consumes)]

    # ── one node ────────────────────────────────────────────────────────────

    async def _run_node(self, n: NodeRun) -> None:
        mp, gw = self.deps.marketplace, self.deps.gateway
        n.decision = mp.select(n.capability, self._ctx())
        if n.decision.chosen is None:
            return self._gap(n, f"no eligible candidate ({n.decision.rule})", stage="select",
                             candidates=[c.model_dump() for c in n.decision.candidates])
        listing: Listing | None = tuple(n.decision.chosen)
        while listing is not None:
            if self._closing:                  # halting/dissolving: never start another attempt
                n.state, n.reason = NodeState.FAILED, "swarm closing"
                return
            if n.attempts >= self.config.max_attempts:
                return self._gap(n, f"{self.config.max_attempts} attempts used", stage="recovery")
            card = self.deps.cards(listing[0])
            spec = card.levels.get(listing[1])
            if spec is None:
                return self._gap(n, f"{listing[0]} has no level {listing[1]}", stage="recovery")
            if self.cost_spent + spec.cost > self.config.budget_cost:
                return self._gap(n, "investigation budget exhausted", stage="recovery")
            self.cost_spent += spec.cost
            n.attempts += 1
            n.seq += 1
            n.chain.append(listing)
            env = self._envelope(n, listing, card, spec)
            self.emit("task_delegated", {
                "task_id": n.task_id, "attempt_id": env.attempt_id, "capability": n.capability,
                "agent_id": listing[0], "level": listing[1], "depth": env.depth, "parent_task_id": env.parent_task_id,
                "delegated_by": n.node.delegated_by, "inputs": {t: len(v) for t, v in sorted(env.inputs.items())}})

            kill_s = self.config.safety_kill_l3_s if spec.kind == "llm" else self.config.safety_kill_s
            res, err = None, None
            self.agent_gateway._issue(env, card)
            try:
                res = await asyncio.wait_for(self.deps.host.run(card, env, self.agent_gateway), timeout=kill_s)
            except asyncio.TimeoutError:
                err = f"safety kill: no result within {kill_s}s"
            except asyncio.CancelledError:
                me = asyncio.current_task()
                if me is not None and me.cancelling():
                    raise                                   # the swarm itself is shutting this task down
                err = "agent host cancelled the attempt"
            except Exception as e:  # noqa: BLE001 - a crashing agent is a normal event here
                err = f"{type(e).__name__}: {e}"
            finally:
                self.agent_gateway._retire(env.attempt_id)  # a lingering agent can't use this grant any more

            served = gw.served(env.attempt_id)
            if res is None and served:
                # The agent fetched evidence, then failed (e.g. the gateway aborted it at 2×SLA): that's a graded
                # failure, not a crash, so the ladder can offer an upgrade instead of a blind retry.
                in_scope = sum(c.get("total_in_scope", 0) for c in served if isinstance(c, dict))
                res = AgentResult(status="failed", claims=[], artifacts={},
                                  coverage={"accounted": 0, "in_scope": in_scope})
            grade = None
            if res is not None:
                self.emit("result_received", {"attempt_id": env.attempt_id, "agent_id": listing[0],
                                              "status": res.status, "claims": len(res.claims),
                                              "artifacts": {t: len(v) for t, v in sorted(res.artifacts.items())},
                                              "coverage": res.coverage, "error": err})
                grade = mp.grade(env, res, served)
            else:
                self.emit("result_received", {"attempt_id": env.attempt_id, "agent_id": listing[0],
                                              "status": "crashed", "error": err})
            violations = self._violations(env.attempt_id, listing, grade)
            ok = res is not None and res.status != "failed" and not violations and passes(grade, self.config.pass_q)
            n.history.append({"listing": listing, "grade": grade, "violations": violations,
                              "event": "attempt" if res is not None else "crash", "attempt_id": env.attempt_id})
            outcome = {"task_id": n.task_id, "attempt_id": env.attempt_id, "listing": list(listing),
                       "capability": n.capability, "passed": ok,
                       "r": grade.r if grade and not violations and res.status != "failed" else 0.0,
                       "grade": grade.model_dump() if grade else None, "violations": [v.kind for v in violations],
                       "coverage": res.coverage if res else {}, "claim_ids": []}
            self.outcomes.append(outcome)
            if ok:
                return self._accept(n, res, listing, outcome)
            if (res is not None and res.status != "failed" and not violations and res.claims and grade
                    and grade.q > 0 and (n.partial is None or grade.q > n.partial[0])):
                n.partial = (grade.q, res, listing, outcome)   # kept if the node ends as a gap (L2's 2 of 4)
            action = mp.on_failure(listing, grade, violations, n.history)
            listing = await self._recover(n, listing, grade, violations, action)

    def _violations(self, attempt_id: str, listing: Listing, grade: Grade | None) -> list[Violation]:
        """Gateway strikes plus validator strikes (P1's Grade.violations), de-duplicated.
        P1's grade() doesn't know which agent ran, so its violations come with agent_id="" (issue #5 follow-up):
        fill in this attempt's agent and attempt ID so history, outcomes and logs name the right agent."""
        seen, out = set(), []
        for v in [*self.deps.gateway.violations(attempt_id), *(getattr(grade, "violations", None) or [])]:
            key = (v.kind, v.detail)
            if key not in seen:
                seen.add(key)
                fill = {k: val for k, val in (("agent_id", listing[0]), ("attempt_id", attempt_id))
                        if not getattr(v, k, "")}
                out.append(v.model_copy(update=fill) if fill else v)
        return out

    def _ctx(self) -> dict:
        """What the marketplace needs to filter candidates (keys listed in HANDOFF.md for P1)."""
        return {"investigation_id": self.id, "min_level": self.config.min_level, "domain": self.config.domain,
                # L3 agents use the gateway's model, which may differ from the orchestrator's (ORCH_LLM_*)
                "llm_available": llm_available(getattr(self.deps.gateway, "llm_client", self.llm)),
                "budget_left": self.config.budget_cost - self.cost_spent, "exclude_agents": [],
                "producers": sorted({c["agent_id"] for c in self.bb.claims.values()})}

    def _envelope(self, n: NodeRun, listing: Listing, card, spec) -> TaskEnvelope:
        inputs: dict[str, list[dict]] = {}
        for pat in n.node.consumes:
            if pat == "claims":
                inputs["claims"] = self.bb.all_claims()
            else:
                inputs.update(self.bb.matching(pat))
        return TaskEnvelope(
            task_id=n.task_id, attempt_id=f"{n.task_id}#{n.seq}", investigation_id=self.id,
            capability=n.capability, level=listing[1], objective=self.tokenized, inputs=inputs,
            allowed_tools=list(card.tools),
            scope={"entity_ids": self.scope_entities,
                   "time_window": [self.spec.time_window["start"], self.spec.time_window["end"]],
                   "root_investigation_id": self.root_id},      # P4 salts PII tokens by the root (issue #3)
            output_type=n.node.produces[0] if n.node.produces else "",
            budget={"sla_ms": spec.sla_ms, "cost": spec.cost, "max_records": self.config.max_records},
            parent_task_id=n.node.parent_task_id, depth=n.node.depth)

    async def _recover(self, n: NodeRun, listing: Listing, grade: Grade | None, violations: list[Violation],
                       action: RecoveryAction) -> Listing | None:
        """Turn the marketplace's advice into the next listing to try, or None (gap recorded)."""
        while True:
            if self._closing:
                n.state, n.reason = NodeState.FAILED, "swarm closing"
                return None
            if action.kind == "gap" or action.target is None:
                self._gap(n, action.reason, stage="recovery")
                return None
            target = tuple(action.target)
            if action.kind in ("swap", "retry"):
                return target
            # upgrade: always needs a human (PLAN §12: every upgrade needs approval)
            declined = {(h["listing"], h.get("target")) for h in n.history if h["event"] == "upgrade_declined"}
            if (listing, target) in declined:
                self._gap(n, f"upgrade to {target} offered again after a human declined it", stage="recovery")
                return None
            approved = await self._ask_upgrade(n, listing, target, grade, action.reason)
            n.history.append({"listing": listing, "grade": grade, "violations": violations, "target": target,
                              "event": "upgrade_approved" if approved else "upgrade_declined"})
            if approved:
                return target
            action = self.deps.marketplace.on_failure(listing, grade, violations, n.history)

    def _accept(self, n: NodeRun, res: AgentResult, listing: Listing, outcome: dict) -> None:
        if n.rerun_pending:   # the re-run succeeded: only now does it replace the earlier answer
            n.rerun_pending = False
            self.bb.retract(n.task_id)
            for o in self.outcomes:
                if o["task_id"] == n.task_id and o is not outcome:
                    o["superseded"] = True          # P1 / confidence must not count a replaced answer
        outcome["claim_ids"] = self.bb.add_claims(res.claims, agent_id=listing[0], task_id=n.task_id,
                                                  capability=n.capability)
        for t in sorted(res.artifacts):
            self.bb.post(t, res.artifacts[t], n.task_id)
            self.emit("artifact_posted", {"task_id": n.task_id, "agent_id": listing[0], "type": t,
                                          "count": len(res.artifacts[t])})
        n.state, n.final = NodeState.DONE, listing
        self.emit("agent_released", {"task_id": n.task_id, "agent_id": listing[0], "level": listing[1],
                                     "capability": n.capability, "reason": "task complete"})
        if not n.is_post_stage:
            # only a non-empty artifact reveals a need: an empty vendor_ref list means "no subcontractor named"
            self._detect_needs(n, listing[0], {t for t, items in res.artifacts.items() if items})
            self._mark_dirty(n)
        if n.stale:           # an input changed while it ran: keep this answer for now, run it again
            n.stale = False
            self._requeue(n, f"dirty re-run: new input arrived while {n.capability} was running")

    def _gap(self, n: NodeRun, reason: str, *, stage: str, state: NodeState = NodeState.GAP, **extra) -> None:
        if n.rerun_pending and n.final is not None:   # a failed re-run must not erase a good earlier answer
            n.rerun_pending = False
            n.state, n.reason = NodeState.DONE, f"re-run failed ({reason}); earlier result kept"
            self.emit("capability_gap", {"stage": "rerun", "capability": n.capability, "task_id": n.task_id,
                                         "reason": reason, "kept_previous": True, **extra})
            return
        n.state, n.reason = state, reason
        if n.partial is not None and state == NodeState.GAP:   # a gap, but the best partial answer still counts
            q, res, listing, outcome = n.partial
            outcome["claim_ids"] = self.bb.add_claims(res.claims, agent_id=listing[0], task_id=n.task_id,
                                                      capability=n.capability)
            for t in sorted(res.artifacts):
                if res.artifacts[t]:
                    self.bb.post(t, res.artifacts[t], n.task_id)
            n.reason = f"{reason}; partial answer kept from {listing[0]} {listing[1]} (quality {q:g})"
            extra = {**extra, "kept_partial": {"listing": list(listing), "q": q, "claims": len(outcome["claim_ids"])}}
        self.emit("capability_gap", {"stage": stage, "capability": n.capability, "task_id": n.task_id,
                                     "reason": n.reason, **extra})

    # ── adaptation (D6): a new artifact type reveals a new need ─────────────

    def _available(self, t: str) -> bool:
        return t in vocab.SEED_TYPES or bool(self.bb.get(t)) or any(t in m.node.produces for m in self.main_nodes())

    def _detect_needs(self, n: NodeRun, agent_id: str, posted: set[str]) -> None:
        consumed = {t for m in self.nodes.values() for t in m.node.consumes if not is_wildcard(t)}
        for t in sorted(posted - consumed - set(vocab.SEED_TYPES)):
            for cap in sorted(self.catalogue.values(), key=lambda c: c.id):
                if t not in cap.consumes or cap.id in self.nodes or cap.id in vocab.POST_STAGES:
                    continue
                if not all(self._available(x) for x in cap.consumes if x != t and not is_wildcard(x)):
                    continue
                depth = n.node.depth + 1
                cap_hit = ("depth cap" if depth > self.config.max_depth
                           else "node cap" if len(self.main_nodes()) >= self.config.max_nodes else None)
                if cap_hit:
                    self.emit("capability_gap", {"stage": "recruit", "capability": cap.id, "artifact_type": t,
                                                 "reason": f"{cap_hit} reached"})
                    continue
                node = PlanNode(capability=cap.id, consumes=cap.consumes, produces=cap.produces, origin="runtime",
                                depth=depth, parent_task_id=n.task_id, delegated_by=agent_id)
                self.nodes[cap.id] = NodeRun(node=node, task_id=f"{self.id}:{cap.id}")
                self.emit("need_detected", {"artifact_type": t, "capability": cap.id, "delegated_by": agent_id,
                                            "parent_task_id": n.task_id, "depth": depth})

    def _mark_dirty(self, n: NodeRun) -> None:
        """Consumers of n's output that ran without it re-run once (cap: max_dirty_reruns): finished ones now,
        running ones as soon as they finish."""
        for m in self.main_nodes():
            if m is n or m.dirty_reruns >= self.config.max_dirty_reruns:
                continue
            if not any(fnmatchcase(p, pat) for p in n.node.produces for pat in m.node.consumes):
                continue
            if m.state == NodeState.DONE:
                self._requeue(m, f"dirty re-run: new input from {n.capability}", parent=n.task_id)
            elif m.state in (NodeState.RUNNING, NodeState.WAITING_HUMAN):
                m.stale = True

    def _requeue(self, m: NodeRun, reason: str, parent: str | None = None) -> None:
        m.rerun_pending = True                  # earlier claims/artifacts stay until the re-run succeeds
        m.state, m.attempts, m.history = NodeState.PENDING, 0, []
        m.dirty_reruns += 1
        self.emit("need_detected", {"capability": m.capability, "reason": reason, "parent_task_id": parent})

    # ── human gates ─────────────────────────────────────────────────────────

    async def _ask_upgrade(self, n: NodeRun, frm: Listing, to: Listing, grade: Grade | None, reason: str) -> bool:
        cost_from = self.deps.cards(frm[0]).levels[frm[1]].cost
        to_spec = self.deps.cards(to[0]).levels.get(to[1])
        payload = {"task_id": n.task_id, "capability": n.capability, "from": list(frm), "to": list(to),
                   "failed_checks": (grade.reasons if grade and grade.reasons else [reason]),
                   "grade": grade.model_dump() if grade else None,
                   "extra_cost": (to_spec.cost - cost_from) if to_spec else None}
        if to_spec is not None and to_spec.kind == "llm":
            payload["note"] = "sends tokenized text to the external LLM"
        req = self._new_request("upgrade_approval", payload)
        decision, _ = await self._await_human(req, self.config.approval_timeout_s, n)
        return decision == "approve"

    def _new_request(self, kind: str, payload: dict) -> HumanRequest:
        self._hr_seq += 1
        return HumanRequest(request_id=f"{self.id}:HR{self._hr_seq}", kind=kind, payload=payload)

    async def _await_human(self, req: HumanRequest, timeout: float | None,
                           n: NodeRun | None = None) -> tuple[str, str]:
        """Open a request, wait for answer() or the timeout. No answer in time = the request's default (deny)."""
        fut = asyncio.get_running_loop().create_future()
        self.requests[req.request_id], self.open_requests[req.request_id] = fut, req
        self.emit("human_request_opened", {"request_id": req.request_id, "kind": req.kind, "payload": req.payload,
                                           "default": req.default, "timeout_s": timeout})
        if n is not None:
            n.state = NodeState.WAITING_HUMAN
            self._refresh_waiting()
        try:
            await asyncio.wait({fut}, timeout=timeout)   # unlike wait_for, never drops an answer at the deadline
            if fut.done() and not fut.cancelled():
                (decision, by), timed_out = fut.result(), False
            else:
                fut.cancel()
                decision, by, timed_out = req.default, "timeout", True
        finally:
            self.requests.pop(req.request_id, None)
            self.open_requests.pop(req.request_id, None)
        self.emit("human_request_answered", {"request_id": req.request_id, "decision": decision, "by": by,
                                             "timed_out": timed_out}, actor=by)
        if n is not None and n.state == NodeState.WAITING_HUMAN:
            n.state = NodeState.RUNNING
            self._refresh_waiting()
        return decision, by

    def answer(self, request_id: str, decision: str, by: str) -> None:
        if request_id == self.review_request_id:
            raise ReviewError("the final review is answered with review(), not answer()")
        fut = self.requests.get(request_id)
        if fut is None or fut.done():
            raise KeyError(f"no open request {request_id}")
        approve = decision.lower() in ("approve", "approved", "yes")
        if approve:   # denying is always safe; approving needs someone other than the requester (maker-checker)
            self._check_approver(by, "approve this request")
        fut.set_result(("approve" if approve else "deny", by))

    def _check_approver(self, by: str, what: str) -> None:
        if by == self.requester:
            raise ReviewError(f"the requester cannot {what} (maker-checker)")
        if self.config.approvers is not None and by not in self.config.approvers:
            raise ReviewError(f"{by} is not an approver")

    def _refresh_waiting(self) -> None:
        if self.state not in (SwarmState.ACTIVE, SwarmState.AWAITING_HUMAN):
            return
        live = [m for m in self.nodes.values() if m.state in (NodeState.RUNNING, NodeState.WAITING_HUMAN)]
        all_waiting = bool(live) and all(m.state == NodeState.WAITING_HUMAN for m in live)
        if self.state == SwarmState.ACTIVE and all_waiting:
            self.set_state(SwarmState.AWAITING_HUMAN, "every running task is waiting for a human")
        elif self.state == SwarmState.AWAITING_HUMAN and not all_waiting:
            self.set_state(SwarmState.ACTIVE, "a task is running again")

    # Access escalation (PLAN §5.2 "asking is not grabbing"): an agent asked the gateway for a restricted
    # resource. P2 shows the request to a human, audits the answer and tells the gateway (default deny).
    def open_access_request(self, req: HumanRequest) -> None:
        """Called from SwarmGateway, possibly off the event-loop thread, so it only schedules work."""
        if self._loop is None or self._closing or self.state in FINISHED:
            self._resolve_access(req.request_id, False)
            return
        if req.request_id in self._access_seen:
            return                                      # the same ask again: one request, one answer
        self._access_seen.add(req.request_id)
        self._loop.call_soon_threadsafe(self._start_access_wait, req)

    def _start_access_wait(self, req: HumanRequest) -> None:
        if self._closing or self.state in FINISHED:      # closed between the ask and this callback
            self._access_seen.discard(req.request_id)
            self._resolve_access(req.request_id, False)
            return
        task = asyncio.ensure_future(self._access_wait(req))
        self._access_tasks.add(task)
        task.add_done_callback(self._access_tasks.discard)

    async def _access_wait(self, req: HumanRequest) -> None:
        try:
            decision, _ = await self._await_human(req, self.config.approval_timeout_s)
            self._resolve_access(req.request_id, decision == "approve")
        finally:
            self._access_seen.discard(req.request_id)

    def _resolve_access(self, request_id: str, approved: bool) -> None:
        resolve = getattr(self.deps.gateway, "resolve_access", None)
        if resolve is not None:
            try:
                resolve(request_id, approved)
            except Exception:  # noqa: BLE001 - an unknown/expired request must not break the swarm
                pass

    # ── consolidation ───────────────────────────────────────────────────────

    async def _challenge(self) -> None:
        n = self.nodes.get("evidence.challenge")
        if n is None:
            return
        if not self.bb.claims:
            n.state, n.reason = NodeState.DONE, "skipped: no claims to challenge"
            return
        n.state = NodeState.RUNNING
        try:
            await self._run_node(n)
        except Exception as e:  # noqa: BLE001 - a broken challenger costs the challenge, not the investigation
            return self._gap(n, f"challenge failed: {e!r}", stage="challenge", state=NodeState.FAILED)
        known = set(self.bb.claims)
        good = [v for v in self.bb.get("verdicts") if isinstance(v, dict) and v.get("claim_id") in known
                and v.get("verdict") in VERDICTS]          # malformed verdicts are ignored, never fatal
        for v in sorted(good, key=lambda v: v["claim_id"]):
            self.verdicts[v["claim_id"]] = v
            self.emit("claim_challenged", {"claim_id": v["claim_id"], "verdict": v["verdict"],
                                           "reason": str(v.get("reason", "")),
                                           "challenger": n.final[0] if n.final else None})

    def decision_hash(self) -> str:
        """Same objective + same marketplace state + same human answers -> same hash. Scores are left out."""
        return sha256_hex(canonical_json({
            "plan": self.plan.capabilities if self.plan else [],
            "plan_gaps": [g["type"] for g in self.plan.gaps] if self.plan else [],
            "nodes": [{"capability": c, "chain": [list(x) for x in n.chain], "state": n.state.value}
                      for c, n in sorted(self.nodes.items())]}))

    async def _consolidate(self) -> None:
        nodes = sorted(self.nodes.values(), key=lambda n: n.capability)
        swarm = [{"capability": n.capability, "agent_id": n.final[0], "level": n.final[1], "origin": n.node.origin,
                  "delegated_by": n.node.delegated_by} for n in nodes if n.final]
        node_gaps = [{"capability": n.capability, "reason": n.reason} for n in nodes
                     if n.state in (NodeState.GAP, NodeState.FAILED)]
        self.insight = consolidator.build_insight(
            investigation_id=self.id, objective=self.tokenized, spec=self.spec, claims=self.bb.all_claims(),
            verdicts=self.verdicts, hypotheses=self.bb.get("hypotheses"), swarm=swarm, plan_gaps=self.plan.gaps,
            node_gaps=node_gaps, outcomes=sorted(self.outcomes, key=attempt_order),
            decision_hash=self.decision_hash())
        if self.config.narrative and self.llm is not None:
            self.insight.narrative = await asyncio.to_thread(consolidator.write_narrative, self.llm, self.insight)
        self.insight_hash = self.insight.content_hash()
        for k in self.insight.contradictions:
            self.emit("contradiction_found", k, actor="consolidator")
        self.emit("insight_assembled", {"insight_hash": self.insight_hash, "decision_hash": self.insight.decision_hash,
                                        "confidence": self.insight.confidence,
                                        "findings": len(self.insight.findings),
                                        "contradictions": len(self.insight.contradictions),
                                        "unsupported": len(self.insight.unsupported), "gaps": len(self.insight.gaps)},
                  actor="consolidator")

    def _open_final_review(self) -> None:
        req = self._new_request("final_review", {"insight_hash": self.insight_hash,
                                                 "decision_hash": self.insight.decision_hash})
        self.review_request_id = req.request_id
        self.open_requests[req.request_id] = req
        self.emit("human_request_opened", {"request_id": req.request_id, "kind": req.kind, "payload": req.payload,
                                           "default": req.default, "timeout_s": None})

    # ── review and dissolution ──────────────────────────────────────────────

    def review(self, decision: str, by: str, note: str, rejected_claims: list[str] | None = None,
               insight_hash: str | None = None) -> None:
        if self.state != SwarmState.IN_REVIEW or self._reviewed:
            raise ReviewError(f"investigation is {self.state.value}"
                              + (" and already reviewed" if self._reviewed else ", not IN_REVIEW"))
        self._check_approver(by, "review their own investigation")
        if decision not in ("approve", "reject", "further"):
            raise ReviewError(f"decision must be approve|reject|further, got {decision!r}")
        if insight_hash is not None and insight_hash != self.insight_hash:
            raise ReviewError("the insight you reviewed is not the current one (hash mismatch)")
        self._reviewed = True        # set before anything awaits: a second review() is refused
        rejected = sorted(set(rejected_claims or []))
        self.emit("review_decision", {"decision": decision, "by": by, "note": note, "insight_hash": self.insight_hash,
                                      "rejected_claims": rejected}, actor=by)
        self.open_requests.pop(self.review_request_id, None)
        self.emit("human_request_answered", {"request_id": self.review_request_id, "decision": decision, "by": by,
                                             "timed_out": False}, actor=by)
        self.verdict = decision
        blamed = blame(rejected, self.bb.claims)
        for o in self.outcomes:
            o["challenge"] = {c: self.verdicts[c]["verdict"] for c in o["claim_ids"] if c in self.verdicts}
            o["blamed"] = bool(blamed & set(o["claim_ids"]))
            if o["blamed"]:
                o["r"] = 0.0

    def _deny_pending(self, by: str) -> None:
        for fut in self.requests.values():
            if not fut.done():
                fut.set_result(("deny", by))

    async def dissolve(self) -> bool:
        if self._closing:
            return self.state == SwarmState.DISSOLVED
        self._closing = True
        return await self._teardown(self.verdict or "closed")

    async def halt(self, reason: str) -> None:
        """Stop everything, then tear down safely. Stays HALTED only if grants can't be revoked."""
        if self._closing or self.state in FINISHED:
            return
        self.set_state(SwarmState.HALTED, reason)
        self._closing = True
        self._deny_pending("halt")
        await asyncio.sleep(0)                       # let waiting tasks log their (denied) answer
        for t in list(self._running):
            t.cancel()
        if self._running:
            await asyncio.gather(*self._running, return_exceptions=True)
        await self._teardown("halted")

    async def _teardown(self, verdict: str) -> bool:
        try:
            return await self._teardown_steps(verdict)
        finally:
            self.closed = True

    async def _teardown_steps(self, verdict: str) -> bool:
        try:
            self._deny_pending(f"closing ({verdict})")   # open access requests die with the swarm
            if self._access_tasks:                        # let them log their answer before the dissolution event
                await asyncio.gather(*list(self._access_tasks), return_exceptions=True)
            left = self.deps.gateway.revoke_all(self.id)
            if left != 0:
                if self.state != SwarmState.HALTED:
                    self.set_state(SwarmState.HALTED, f"{left} grants still active after revoke_all")
                return False
            for o in self.outcomes:
                o.setdefault("review", verdict)
            if self.consistency_check:
                changes, settlement = [], "skipped: consistency check"
            else:
                changes = self.deps.marketplace.settle(self.id, sorted(self.outcomes, key=attempt_order))
                settlement = "settled"
            self.set_state(SwarmState.DISSOLVED, f"closed: {verdict}")
            self.sealed = self._seal()
            self.emit("swarm_dissolved", {"verdict": verdict, "grants_left": 0, "score_changes": changes,
                                          "settlement": settlement,
                                          "insight_hash": self.insight_hash,
                                          "decision_hash": self.insight.decision_hash if self.insight else None,
                                          "children": self.children, "sealed": self.sealed})
            self.audit_verified = self.deps.audit.verify(self.id)   # after the last event, so it covers it
            if self.deps.checkpoint is not None:
                self.deps.checkpoint(self.id)                        # P1's audit checkpoint, if wired
            return True
        except Exception as e:  # noqa: BLE001
            self.error = f"teardown failed: {type(e).__name__}: {e}"
            if self.state not in FINISHED:
                self.set_state(SwarmState.HALTED, self.error)
            return False

    def _seal(self) -> list[str]:
        """PII tokens are keyed by the root investigation (P4, issue #3), and sealing any family member seals the
        root's vault. So seal only the root, and only once the whole family (root + children) is finished."""
        if self.deps.seal_vault is None or not (self.family_done is None or self.family_done()):
            return []
        self.deps.seal_vault(self.root_id)
        return [self.root_id]


class SwarmGateway:
    """The gateway P2 hands the agent host (`AgentHost.run(card, env, gateway)`).

    P4's review of issue #3: an agent must not write its own grant, and must not read evidence served to other
    agents. So this wrapper exposes only four calls, and checks each one:
      - open_grant: only for the exact envelope and card P2 issued, while that attempt is still running.
        Asking twice gives the same grant back. The grant is always opened from P2's own copy of the envelope.
      - call / llm / request_access: only with a grant opened here, while its attempt is still running.
    served, violations and the orchestrator-only calls (resolve_access, revoke_all, seal, reveal, tokenize) are
    not exposed; P2 reads served/violations from the real gateway itself when grading.
    Refusals raise `Denied`, as P4's gateway does, so the host treats them like any other gateway denial.
    May be called from a host worker thread, hence the lock."""

    def __init__(self, inner, swarm: "Swarm"):
        self._inner, self._swarm = inner, swarm
        self._lock = threading.Lock()
        self._issued: dict[str, tuple[TaskEnvelope, AgentCard]] = {}   # attempt_id -> what P2 sent the host
        self._grant_of: dict[str, str] = {}                              # attempt_id -> grant_id
        self._live: set[str] = set()                                     # grant_ids of running attempts

    # Swarm-side bookkeeping (not part of the gateway interface).
    def _issue(self, env: TaskEnvelope, card: AgentCard) -> None:
        with self._lock:
            self._issued[env.attempt_id] = (env, card)

    def _retire(self, attempt_id: str) -> None:
        with self._lock:
            self._issued.pop(attempt_id, None)
            self._live.discard(self._grant_of.pop(attempt_id, None))

    def _check(self, grant_id: str) -> None:
        with self._lock:
            if grant_id not in self._live:
                raise Denied("grant is not open for a running attempt of this swarm")

    def open_grant(self, env, card):
        attempt_id = getattr(env, "attempt_id", None)
        with self._lock:
            issued = self._issued.get(attempt_id)
            if issued is None:
                raise Denied("no running attempt for this envelope")
            if env != issued[0] or card != issued[1]:
                raise Denied("envelope or card differs from what the orchestrator issued for this attempt")
            if attempt_id in self._grant_of:
                return self._grant_of[attempt_id]
            gid = self._inner.open_grant(*issued)
            self._grant_of[attempt_id] = gid
            self._live.add(gid)
            return gid

    def call(self, grant_id, tool, args):
        self._check(grant_id)
        return self._inner.call(grant_id, tool, args)

    def llm(self, grant_id, messages, schema):
        self._check(grant_id)
        return self._inner.llm(grant_id, messages, schema)

    def request_access(self, grant_id, resource, reason) -> HumanRequest:
        self._check(grant_id)
        req = self._inner.request_access(grant_id, resource, reason)
        self._swarm.open_access_request(req)
        return req


def blame(rejected: list[str], claims: dict[str, dict]) -> set[str]:
    """First wrong node (PLAN §5.1): a rejected claim is blamed unless it was derived from another rejected claim."""
    r = set(rejected)
    return {c for c in r if c in claims and not (set(claims[c].get("derived_from", [])) & r)}
