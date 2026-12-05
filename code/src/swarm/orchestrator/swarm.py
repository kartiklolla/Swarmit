"""Swarm manager (PLAN §4.3–4.9): runs one investigation from FORMING to DISSOLVED.

    FORMING        intake + plan, nodes created, seed artifacts posted
    ACTIVE         ready-queue: a node runs once every planned producer of what it consumes has finished
      (AWAITING_HUMAN when every running node is waiting for a human)
    CONSOLIDATING  Challenge post-stage, then the insight is assembled
    IN_REVIEW      a final_review request is open; a human approves / rejects / asks for more
    DISSOLVED      grants revoked (asserted 0), vault sealed, scores settled, audit verified
    HALTED         something unrecoverable, or grants still open after revoke

Each node (one capability) loops: select -> delegate -> grade -> pass, or ask Marketplace.on_failure what
to do (swap / retry / upgrade-with-human-approval / gap).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from swarm.contracts import (AgentResult, Capability, DecisionRecord, Grade, HumanRequest, Listing, RecoveryAction,
                             TaskEnvelope, Violation, canonical_json, sha256_hex)
from swarm.orchestrator import consolidator, vocab
from swarm.orchestrator.blackboard import Blackboard
from swarm.orchestrator.deps import OrchestratorConfig, OrchestratorDeps
from swarm.orchestrator.intake import parse_objective
from swarm.orchestrator.models import (TERMINAL_NODE_STATES, NodeState, ObjectiveSpec, Plan, PlanNode, RiskInsight,
                                       SwarmState, check_transition)
from swarm.orchestrator.planner import Planner, is_wildcard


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

    @property
    def capability(self) -> str:
        return self.node.capability

    @property
    def is_post_stage(self) -> bool:
        return self.node.origin == "post_stage"


def passes(grade: Grade | None, pass_q: float) -> bool:
    return grade is not None and grade.q >= pass_q and grade.f >= 1.0


class Swarm:
    def __init__(self, investigation_id: str, objective: str, tokenized: str, requester: str,
                 deps: OrchestratorDeps, config: OrchestratorConfig, planner: Planner, *,
                 root_id: str | None = None, parent_id: str | None = None):
        self.id, self.objective, self.tokenized, self.requester = investigation_id, objective, tokenized, requester
        self.deps, self.config, self.planner = deps, config, planner
        self.root_id, self.parent_id = root_id or investigation_id, parent_id
        self.state = SwarmState.FORMING
        self.spec: ObjectiveSpec | None = None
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
        self._hr_seq = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._access_tasks: set[asyncio.Task] = set()
        self.agent_gateway = SwarmGateway(deps.gateway, self)   # what agents see (routes request_access)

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
            self._form()
            self.set_state(SwarmState.ACTIVE, "swarm formed")
            await self._execute()
            self.set_state(SwarmState.CONSOLIDATING, "all tasks finished")
            await self._challenge()
            self._consolidate()
            self.set_state(SwarmState.IN_REVIEW, "insight ready for human review")
            self._open_final_review()
        except Exception as e:  # noqa: BLE001 - anything unexpected halts the swarm safely
            self.error = f"{type(e).__name__}: {e}"
            self.halt(self.error)

    def _form(self) -> None:
        tok = (lambda t: self.deps.tokenize(t, self.root_id)) if self.deps.tokenize else None
        intake = parse_objective(self.objective, self.deps.entity_index, llm=self.deps.llm, tokenize=tok,
                                 asof=self.config.asof)
        self.spec = intake.spec
        self.emit("objective_parsed", {"spec": self.spec.model_dump(), "outputs_source": intake.outputs_source,
                                       "objective": intake.tokenized_objective}, actor="intake")
        catalogue = self.deps.marketplace.capabilities()
        self.catalogue = {c.id: c for c in catalogue}
        self.plan = self.planner.plan(self.spec, intake.tokenized_objective, catalogue, self.deps.sources)
        self.emit("plan_proposed", {"source": self.plan.source, "capabilities": self.plan.capabilities,
                                    "rationale": self.plan.rationale, "rejected_ids": self.plan.rejected_ids,
                                    "spec_key": self.plan.spec_key}, actor="planner")
        self.emit("plan_validated", {"capabilities": self.plan.capabilities, "required_types": self.plan.required_types,
                                     "nodes": [{"capability": n.capability, "origin": n.origin} for n in self.plan.nodes],
                                     "gaps": self.plan.gaps}, actor="planner")
        for g in self.plan.gaps:
            self.emit("capability_gap", {"stage": "plan", **g}, actor="planner")
        for node in self.plan.nodes:
            self.nodes[node.capability] = NodeRun(node=node, task_id=f"{self.id}:{node.capability}")
        self.bb.post("entity_set", [{"entity_ids": self.spec.entity_ids}], "intake")
        self.bb.post("objective_spec", [self.spec.model_dump()], "intake")
        self.bb.post("time_window", [self.spec.time_window], "intake")

    async def _execute(self) -> None:
        running: dict[asyncio.Task, NodeRun] = {}
        while True:
            for n in self._ready():
                n.state = NodeState.RUNNING
                running[asyncio.create_task(self._run_node(n))] = n
            if not running:
                break
            done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                n = running.pop(t)
                if t.exception() is not None:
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

            res, err = None, None
            try:
                res = await asyncio.wait_for(self.deps.host.run(card, env, self.agent_gateway),
                                             timeout=self.config.safety_kill_s)
            except asyncio.TimeoutError:
                err = f"safety kill: no result within {self.config.safety_kill_s}s"
            except Exception as e:  # noqa: BLE001 - a crashing agent is a normal event here
                err = f"{type(e).__name__}: {e}"
            violations = gw.violations(env.attempt_id)
            grade = None
            if res is not None:
                self.emit("result_received", {"attempt_id": env.attempt_id, "agent_id": listing[0],
                                              "status": res.status, "claims": len(res.claims),
                                              "artifacts": {t: len(v) for t, v in sorted(res.artifacts.items())},
                                              "coverage": res.coverage})
                grade = mp.grade(env, res, gw.served(env.attempt_id))
            else:
                self.emit("result_received", {"attempt_id": env.attempt_id, "agent_id": listing[0],
                                              "status": "crashed", "error": err})
            ok = res is not None and res.status != "failed" and not violations and passes(grade, self.config.pass_q)
            n.history.append({"listing": listing, "grade": grade, "violations": violations,
                              "event": "attempt" if res is not None else "crash", "attempt_id": env.attempt_id})
            outcome = {"task_id": n.task_id, "attempt_id": env.attempt_id, "listing": list(listing),
                       "capability": n.capability, "passed": ok, "r": grade.r if grade and not violations else 0.0,
                       "grade": grade.model_dump() if grade else None, "violations": [v.kind for v in violations],
                       "coverage": res.coverage if res else {}, "claim_ids": []}
            self.outcomes.append(outcome)
            if ok:
                return self._accept(n, res, listing, outcome)
            action = mp.on_failure(listing, grade, violations, n.history)
            listing = await self._recover(n, listing, grade, violations, action)

    def _ctx(self) -> dict:
        """What the marketplace needs to filter candidates (keys listed in HANDOFF.md for P1)."""
        return {"investigation_id": self.id, "min_level": self.config.min_level, "domain": self.config.domain,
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
            scope={"entity_ids": self.spec.entity_ids,
                   "time_window": [self.spec.time_window["start"], self.spec.time_window["end"]]},
            output_type=n.node.produces[0] if n.node.produces else "",
            budget={"sla_ms": spec.sla_ms, "cost": spec.cost, "max_records": self.config.max_records},
            parent_task_id=n.node.parent_task_id, depth=n.node.depth)

    async def _recover(self, n: NodeRun, listing: Listing, grade: Grade | None, violations: list[Violation],
                       action: RecoveryAction) -> Listing | None:
        """Turn the marketplace's advice into the next listing to try, or None (gap recorded)."""
        while True:
            if action.kind == "gap" or action.target is None:
                self._gap(n, action.reason, stage="recovery")
                return None
            target = tuple(action.target)
            if action.kind in ("swap", "retry"):
                return target
            # upgrade: always needs a human (PLAN §12: every upgrade needs approval)
            approved = await self._ask_upgrade(n, listing, target, grade, action.reason)
            n.history.append({"listing": listing, "grade": grade, "violations": violations, "target": target,
                              "event": "upgrade_approved" if approved else "upgrade_declined"})
            if approved:
                return target
            action = self.deps.marketplace.on_failure(listing, grade, violations, n.history)

    def _accept(self, n: NodeRun, res: AgentResult, listing: Listing, outcome: dict) -> None:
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
            self._detect_needs(n, listing[0], set(res.artifacts))
            self._mark_dirty(n)

    def _gap(self, n: NodeRun, reason: str, *, stage: str, state: NodeState = NodeState.GAP, **extra) -> None:
        n.state, n.reason = state, reason
        self.emit("capability_gap", {"stage": stage, "capability": n.capability, "task_id": n.task_id,
                                     "reason": reason, **extra})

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
        """A consumer that already finished without n's output re-runs once (cap: max_dirty_reruns)."""
        for m in self.main_nodes():
            if m is n or m.state != NodeState.DONE or m.dirty_reruns >= self.config.max_dirty_reruns:
                continue
            if any(fnmatchcase(p, pat) for p in n.node.produces for pat in m.node.consumes):
                self.bb.retract(m.task_id)
                m.state, m.attempts, m.final = NodeState.PENDING, 0, None
                m.dirty_reruns += 1
                self.emit("need_detected", {"capability": m.capability, "reason": "dirty re-run: new input from "
                                            + n.capability, "parent_task_id": n.task_id})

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
        timed_out = False
        try:
            decision, by = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            decision, by, timed_out = req.default, "timeout", True   # default deny
        finally:
            self.requests.pop(req.request_id, None)
            self.open_requests.pop(req.request_id, None)
        self.emit("human_request_answered", {"request_id": req.request_id, "decision": decision, "by": by,
                                             "timed_out": timed_out}, actor=by)
        if n is not None:
            n.state = NodeState.RUNNING
            self._refresh_waiting()
        return decision, by

    # Access escalation (PLAN §5.2 "asking is not grabbing"): an agent asked the gateway for a restricted
    # resource. P2 shows the request to a human, audits the answer and tells the gateway (default deny).
    def open_access_request(self, req: HumanRequest) -> None:
        """Called from SwarmGateway, possibly off the event loop thread, so it only schedules work."""
        if self._loop is None or self.state in (SwarmState.DISSOLVED, SwarmState.HALTED):
            self._resolve_access(req.request_id, False)
            return
        self._loop.call_soon_threadsafe(self._start_access_wait, req)

    def _start_access_wait(self, req: HumanRequest) -> None:
        task = asyncio.ensure_future(self._access_wait(req))
        self._access_tasks.add(task)
        task.add_done_callback(self._access_tasks.discard)

    async def _access_wait(self, req: HumanRequest) -> None:
        decision, _ = await self._await_human(req, self.config.approval_timeout_s)
        self._resolve_access(req.request_id, decision == "approve")

    def _resolve_access(self, request_id: str, approved: bool) -> None:
        resolve = getattr(self.deps.gateway, "resolve_access", None)
        if resolve is not None:
            try:
                resolve(request_id, approved)
            except Exception:  # noqa: BLE001 - an unknown/expired request must not break the swarm
                pass

    def answer(self, request_id: str, decision: str, by: str) -> None:
        fut = self.requests.get(request_id)
        if fut is None or fut.done():
            raise KeyError(f"no open request {request_id}")
        fut.set_result(("approve" if decision.lower() in ("approve", "approved", "yes") else "deny", by))

    def _refresh_waiting(self) -> None:
        if self.state not in (SwarmState.ACTIVE, SwarmState.AWAITING_HUMAN):
            return
        live = [m for m in self.nodes.values() if m.state in (NodeState.RUNNING, NodeState.WAITING_HUMAN)]
        all_waiting = bool(live) and all(m.state == NodeState.WAITING_HUMAN for m in live)
        if self.state == SwarmState.ACTIVE and all_waiting:
            self.set_state(SwarmState.AWAITING_HUMAN, "every running task is waiting for a human")
        elif self.state == SwarmState.AWAITING_HUMAN and not all_waiting:
            self.set_state(SwarmState.ACTIVE, "human answered")

    # ── consolidation ───────────────────────────────────────────────────────

    async def _challenge(self) -> None:
        n = self.nodes.get("evidence.challenge")
        if n is None:
            return
        if not self.bb.claims:
            n.state, n.reason = NodeState.DONE, "skipped: no claims to challenge"
            return
        n.state = NodeState.RUNNING
        await self._run_node(n)
        for v in sorted(self.bb.get("verdicts"), key=lambda v: v.get("claim_id", "")):
            self.verdicts[v["claim_id"]] = v
            self.emit("claim_challenged", {"claim_id": v["claim_id"], "verdict": v.get("verdict"),
                                           "reason": v.get("reason", ""),
                                           "challenger": n.final[0] if n.final else None})

    def decision_hash(self) -> str:
        """Same objective + same marketplace state + same human answers -> same hash. Scores are left out."""
        return sha256_hex(canonical_json({
            "plan": self.plan.capabilities if self.plan else [],
            "plan_gaps": [g["type"] for g in self.plan.gaps] if self.plan else [],
            "nodes": [{"capability": c, "chain": [list(x) for x in n.chain], "state": n.state.value}
                      for c, n in sorted(self.nodes.items())]}))

    def _consolidate(self) -> None:
        swarm = [{"capability": n.capability, "agent_id": n.final[0], "level": n.final[1], "origin": n.node.origin,
                  "delegated_by": n.node.delegated_by} for n in self.nodes.values() if n.final]
        node_gaps = [{"capability": n.capability, "reason": n.reason} for n in self.nodes.values()
                     if n.state in (NodeState.GAP, NodeState.FAILED)]
        self.insight = consolidator.build_insight(
            investigation_id=self.id, objective=self.tokenized, spec=self.spec, claims=self.bb.all_claims(),
            verdicts=self.verdicts, hypotheses=self.bb.get("hypotheses"), swarm=swarm, plan_gaps=self.plan.gaps,
            node_gaps=node_gaps, outcomes=self.outcomes, decision_hash=self.decision_hash())
        if self.config.narrative and self.deps.llm is not None:
            self.insight.narrative = consolidator.write_narrative(self.deps.llm, self.insight)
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

    def review(self, decision: str, by: str, note: str, rejected_claims: list[str] | None = None) -> None:
        if self.state != SwarmState.IN_REVIEW:
            raise ReviewError(f"investigation is {self.state.value}, not IN_REVIEW")
        if by == self.requester:
            raise ReviewError("the requester cannot review their own investigation (maker-checker)")
        if decision not in ("approve", "reject", "further"):
            raise ReviewError(f"decision must be approve|reject|further, got {decision!r}")
        rejected = sorted(set(rejected_claims or []))
        self.emit("review_decision", {"decision": decision, "by": by, "note": note, "insight_hash": self.insight_hash,
                                      "rejected_claims": rejected}, actor=by)
        self.open_requests.pop(self.review_request_id, None)
        self.emit("human_request_answered", {"request_id": self.review_request_id, "decision": decision, "by": by,
                                             "timed_out": False}, actor=by)
        self.verdict = decision
        blamed = blame(rejected, self.bb.claims)
        for o in self.outcomes:
            o["review"] = decision
            o["challenge"] = {c: self.verdicts[c]["verdict"] for c in o["claim_ids"] if c in self.verdicts}
            o["blamed"] = bool(blamed & set(o["claim_ids"]))
            if o["blamed"]:
                o["r"] = 0.0

    def _deny_pending(self, by: str) -> None:
        for fut in self.requests.values():
            if not fut.done():
                fut.set_result(("deny", by))

    async def dissolve(self) -> bool:
        self._deny_pending("dissolution")      # open access requests die with the swarm
        if self._access_tasks:                 # let them log their answer before the dissolution event
            await asyncio.gather(*list(self._access_tasks), return_exceptions=True)
        left = self.deps.gateway.revoke_all(self.id)
        if left != 0:
            self.halt(f"{left} grants still active after revoke_all", revoke=False)
            return False
        if self.deps.seal_vault:
            # Tokens are salted per root investigation (v1 D4): keep the root vault open while a child lives.
            for inv in sorted({self.id, self.root_id} if not self.children else {self.id} - {self.root_id}):
                self.deps.seal_vault(inv)
        changes = self.deps.marketplace.settle(self.id, self.outcomes)
        verified = self.deps.audit.verify(self.id)
        self.set_state(SwarmState.DISSOLVED, f"review: {self.verdict}")
        self.emit("swarm_dissolved", {"verdict": self.verdict, "grants_left": 0, "score_changes": changes,
                                      "audit_verified": verified, "insight_hash": self.insight_hash,
                                      "decision_hash": self.insight.decision_hash if self.insight else None,
                                      "children": self.children})
        return True

    def halt(self, reason: str, revoke: bool = True) -> None:
        if self.state in (SwarmState.HALTED, SwarmState.DISSOLVED):
            return
        self.set_state(SwarmState.HALTED, reason)
        self._deny_pending("halt")
        if revoke:
            self.deps.gateway.revoke_all(self.id)


class SwarmGateway:
    """The gateway as agents see it: the real one (P4), except that request_access also reaches a human via
    this swarm. Every other call passes straight through."""

    def __init__(self, inner, swarm: "Swarm"):
        self._inner, self._swarm = inner, swarm

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def request_access(self, grant_id: str, resource: str, reason: str) -> HumanRequest:
        req = self._inner.request_access(grant_id, resource, reason)
        self._swarm.open_access_request(req)
        return req


def blame(rejected: list[str], claims: dict[str, dict]) -> set[str]:
    """First wrong node (PLAN §5.1): a rejected claim is blamed unless it was derived from another rejected claim."""
    r = set(rejected)
    return {c for c in r if c in claims and not (set(claims[c].get("derived_from", [])) & r)}
