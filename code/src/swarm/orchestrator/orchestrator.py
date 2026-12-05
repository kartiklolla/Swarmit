"""Orchestrator (contracts.Orchestrator, PLAN §11.2 P2): the front door the API (app.py) calls.

investigate() starts a swarm in the background and returns its ID at once; the swarm then runs by itself.
answer() delivers a human decision to a waiting gate; review() is the final human verdict, after which the
swarm dissolves (and, on "further", a linked child swarm starts).
"""
from __future__ import annotations

import asyncio

from swarm.contracts import HumanRequest
from swarm.orchestrator.consolidator import render_markdown
from swarm.orchestrator.deps import OrchestratorConfig, OrchestratorDeps
from swarm.orchestrator.models import SwarmState
from swarm.orchestrator.planner import Planner
from swarm.orchestrator.swarm import Swarm

SETTLED = (SwarmState.IN_REVIEW, SwarmState.DISSOLVED, SwarmState.HALTED)


class Orchestrator:
    def __init__(self, deps: OrchestratorDeps, config: OrchestratorConfig | None = None):
        self.deps, self.config = deps, config or OrchestratorConfig()
        self.planner = Planner(deps.llm)          # holds the plan cache across investigations
        self.swarms: dict[str, Swarm] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._seq = 0

    # ── contracts.Orchestrator ──────────────────────────────────────────────

    async def investigate(self, objective: str, requester: str, *, parent_id: str | None = None) -> str:
        self._seq += 1
        inv = f"INV-{self._seq:04d}"
        root = self.swarms[parent_id].root_id if parent_id else inv
        tokenized = self.deps.tokenize(objective, root) if self.deps.tokenize else objective
        sw = Swarm(inv, objective, tokenized, requester, self.deps, self.config, self.planner,
                   root_id=root, parent_id=parent_id)
        self.swarms[inv] = sw
        sw.emit("investigation_created", {"objective": tokenized, "requester": requester, "parent_id": parent_id,
                                          "root_id": root})
        self._tasks[inv] = asyncio.create_task(sw.run())
        return inv

    async def answer(self, request_id: str, decision: str, by: str) -> None:
        for sw in self.swarms.values():
            if request_id in sw.requests:
                return sw.answer(request_id, decision, by)
        raise KeyError(f"no open request {request_id}")

    async def review(self, investigation_id: str, decision: str, by: str, note: str,
                     rejected_claims: list[str] | None = None) -> str | None:
        """Returns the child investigation ID when decision == 'further'."""
        sw = self.swarms[investigation_id]
        sw.review(decision, by, note, rejected_claims)
        child = None
        if decision == "further":
            child = await self.investigate(f"{sw.objective} Further investigation requested: {note}", sw.requester,
                                           parent_id=investigation_id)
            sw.children.append(child)
            sw.emit("child_swarm_created", {"child_id": child, "note": note}, actor=by)
        await sw.dissolve()
        return child

    # ── read side (API + tests) ─────────────────────────────────────────────

    def get(self, investigation_id: str) -> dict:
        sw = self.swarms[investigation_id]
        return {
            "investigation_id": sw.id, "state": sw.state.value, "requester": sw.requester,
            "parent_id": sw.parent_id, "children": sw.children, "objective": sw.tokenized,
            "spec": sw.spec.model_dump() if sw.spec else None,
            "plan": sw.plan.model_dump() if sw.plan else None,
            "nodes": [{"capability": n.capability, "state": n.state.value, "origin": n.node.origin,
                       "chain": [list(x) for x in n.chain], "final": list(n.final) if n.final else None,
                       "reason": n.reason} for n in sw.nodes.values()],
            "open_requests": [r.model_dump() for r in sw.open_requests.values()],
            "insight": sw.insight.model_dump() if sw.insight else None,
            "insight_markdown": render_markdown(sw.insight) if sw.insight else None,
            "insight_hash": sw.insight_hash, "decision_hash": sw.decision_hash() if sw.plan else None,
            "verdict": sw.verdict, "error": sw.error,
        }

    def open_requests(self, investigation_id: str | None = None) -> list[HumanRequest]:
        return [r for sw in self.swarms.values() if investigation_id in (None, sw.id)
                for r in sw.open_requests.values()]

    async def wait(self, investigation_id: str, states=SETTLED, timeout: float = 5.0) -> SwarmState:
        """Block until the swarm reaches one of `states` (tests and the CLI demo use this)."""
        sw = self.swarms[investigation_id]
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while sw.state not in states:
            if loop.time() > end:
                raise TimeoutError(f"{investigation_id} still {sw.state.value}")
            await asyncio.sleep(0.001)
        return sw.state

    async def wait_for_request(self, investigation_id: str, kind: str, timeout: float = 5.0) -> HumanRequest:
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while True:
            for r in self.open_requests(investigation_id):
                if r.kind == kind:
                    return r
            if loop.time() > end:
                raise TimeoutError(f"no {kind} request on {investigation_id}")
            await asyncio.sleep(0.001)
