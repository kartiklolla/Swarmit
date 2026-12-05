"""HTTP API (docs/PLAN.md §11.3): the one process that wires P1, P2, P3 and P4 together. The UI talks only to this.

    python -m swarm.app                      # reads .env if present, serves on 0.0.0.0:$APP_PORT

Endpoints:
    GET  /api/info                            service info: domain, demo users, example objectives
    GET  /health                              liveness (Docker HEALTHCHECK)
    POST /api/investigations                  {"objective": str, "requester"?: str, "consistency_check"?: bool}
                                              -> {"investigation_id"}; 422 if not a vendor-risk question
    GET  /api/investigations/{id}             state, plan, nodes, open human requests, insight, hashes
    GET  /api/investigations/{id}/events      audit events as Server-Sent Events (resume with Last-Event-ID)
    POST /api/requests/{request_id}           {"decision": "approve"|"deny", "by": str}  upgrades and data access
    POST /api/investigations/{id}/review      {"decision": "approve"|"reject"|"further", "by", "note"?,
                                               "rejected_claims"?, "insight_hash"?} -> {"child_id"}
    GET  /api/agents                          marketplace scoreboard: score, trust, competence, quarantine
    GET  /api/investigations                  every investigation so far: id, state, objective, hashes
    GET  /api/investigations/{id}/audit       the full hash chain, whether it verifies, the signed checkpoint
    GET  /api/catalog?q=                      searchable registry: agent cards and capabilities
    GET  /api/capabilities/{id}/candidates    who the marketplace would pick now, and why not the others
    POST /api/agents/{agent_id}/reinstate     {"by": str, "note"?: str}  lift a quarantine (approvers only)
    POST /api/reset                           {"by": str}  scores back to their seeds for a rehearsal (approvers)

Human gates: APPROVAL_TIMEOUT_S (default 600) before an unanswered request counts as deny; APPROVERS
(comma-separated, default the demo reviewer) are the only names that may approve, review, reinstate or reset.

There is no login: "requester" and "by" are names the caller states; maker-checker compares them.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from swarm.agents.host import SubprocessAgentHost
from swarm.gateway.gateway import Gateway
from swarm.marketplace import AuditLedger, MarketplaceService, Registry
from swarm.orchestrator import registry as data
from swarm.orchestrator.deps import OrchestratorConfig, OrchestratorDeps
from swarm.orchestrator.llm import LLMClient, llm_available
from swarm.orchestrator.orchestrator import Orchestrator, OutOfDomain
from swarm.orchestrator.swarm import ReviewError

ROOT = Path(__file__).resolve().parents[3]
FROM_ENV = "env"


def load_env(path: Path = ROOT / ".env") -> None:
    """KEY=VALUE lines; # comments; variables already set win. For local runs; Docker passes env directly."""
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#"):
                os.environ.setdefault(key.strip(), value.strip())


def _absolute_cache(llm: LLMClient) -> LLMClient:
    if not llm.cache_dir.is_absolute():
        llm.cache_dir = ROOT / llm.cache_dir
    return llm


def approvers(settings: dict) -> frozenset[str]:
    return frozenset(a.strip() for a in os.getenv("APPROVERS", settings["reviewer"]).split(",") if a.strip())


def llm_from_env() -> LLMClient:
    """P2's OpenAI-compatible client from LLM_*: the model L3 agents use (only the gateway holds it)."""
    return _absolute_cache(LLMClient.from_env())


def orchestrator_llm_from_env(agents_llm):
    """The orchestrator's own model (planner, intake) from ORCH_LLM_*, e.g. OpenAI while L3 agents use Groq.

    ORCH_LLM_MODEL selects it: unset means the orchestrator shares the agents' LLM_* client. Base URL and key may
    be empty with a model set: recorded answers (var/llm_cache, keyed by model) still replay, as for judges."""
    model = os.getenv("ORCH_LLM_MODEL", "").strip()
    if not model:
        if os.getenv("ORCH_LLM_API_KEY") or os.getenv("ORCH_LLM_BASE_URL"):
            raise ValueError("ORCH_LLM_API_KEY/ORCH_LLM_BASE_URL are set but ORCH_LLM_MODEL is not")
        return agents_llm
    return _absolute_cache(LLMClient(
        base_url=os.getenv("ORCH_LLM_BASE_URL", ""), api_key=os.getenv("ORCH_LLM_API_KEY", ""), model=model,
        cache_mode=os.getenv("LLM_CACHE", "readonly"), cache_dir=os.getenv("LLM_CACHE_DIR", "var/llm_cache")))


def configured(llm) -> bool:
    return bool(llm and llm.api_key and llm.base_url and llm.model)


def build(llm=FROM_ENV, orch_llm=FROM_ENV) -> SimpleNamespace:
    """The real parts, wired once (P1's wiring from issue #5). `llm=None` runs without a model.

    `llm` is the L3 agents' model (held by the gateway); `orch_llm` the orchestrator's. Passing `llm` without
    `orch_llm` (tests) uses it for both."""
    from_env = llm == FROM_ENV
    llm = llm_from_env() if from_env else llm
    if orch_llm == FROM_ENV:
        orch_llm = orchestrator_llm_from_env(llm) if from_env else llm
    # Checkpoints are Ed25519-signed with a key made at start-up (PLAN §8). ponytail: in memory, so DB_PATH is
    # unused until P1's ledger can persist.
    ledger = AuditLedger(signer=Ed25519PrivateKey.generate())
    market = MarketplaceService(Registry.from_registry_dir(ROOT / "data" / "registry"), ledger)
    gateway = Gateway(ledger, llm=llm)  # the gateway holds the model for L3 agents (issue #10)
    settings = data.load_settings()
    orch = Orchestrator(OrchestratorDeps(
        marketplace=market, audit=ledger, host=SubprocessAgentHost(audit=ledger), gateway=gateway,
        cards=market.card, checkpoint=ledger.checkpoint, llm=orch_llm, entity_index=data.load_entity_index(),
        sources=data.load_sources(), discovery_entities=data.load_vendor_ids(),
        tokenize=data.p4_tokenizer(gateway), seal_vault=gateway.seal),
        OrchestratorConfig(asof=settings["as_of"], domain=settings["domain"],
                           approval_timeout_s=float(os.getenv("APPROVAL_TIMEOUT_S", "600")),
                           approvers=approvers(settings)))
    return SimpleNamespace(orch=orch, market=market, ledger=ledger, gateway=gateway, settings=settings, llm=llm,
                           orch_llm=orch_llm)


class NewInvestigation(BaseModel):
    objective: str = Field(min_length=3, max_length=2000)
    requester: str | None = Field(default=None, max_length=100)
    consistency_check: bool = False  # demo 1b: a rerun only to show the same swarm; scores are not settled (#13)


class Answer(BaseModel):
    decision: Literal["approve", "deny"]
    by: str = Field(min_length=1, max_length=100)


class Actor(BaseModel):
    by: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=2000)


class Review(BaseModel):
    decision: Literal["approve", "reject", "further"]
    by: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=2000)
    rejected_claims: list[str] = []
    insight_hash: str | None = None


def create_app(llm=FROM_ENV, orch_llm=FROM_ENV) -> FastAPI:
    s = build(llm, orch_llm)
    app = FastAPI(title="Agent Swarm Marketplace", version="1.0")
    app.state.swarm = s
    origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["*"])

    def swarm_or_404(inv: str):
        if inv not in s.orch.swarms:
            raise HTTPException(404, f"no investigation {inv}")
        return s.orch.swarms[inv]

    @app.get("/api/info")  # the UI reads this one
    def index():
        return {"service": "agent-swarm-marketplace", "domain": s.settings["domain"], "as_of": s.settings["as_of"],
                "demo_users": {"requester": s.settings["requester"], "reviewer": s.settings["reviewer"]},
                "example_objectives": s.settings["scenarios"]}

    @app.get("/health")
    def health():
        return {"status": "ok", "llm_configured": configured(s.llm),
                "orchestrator_llm_configured": configured(s.orch_llm),
                "llm_available": llm_available(s.llm)}  # the agents' model: a key, or recorded answers to replay

    @app.post("/api/investigations", status_code=201)
    async def investigate(body: NewInvestigation):
        try:
            inv = await s.orch.investigate(body.objective, body.requester or s.settings["requester"],
                                           consistency_check=body.consistency_check)
        except OutOfDomain as e:
            raise HTTPException(422, str(e)) from None
        return {"investigation_id": inv}

    @app.get("/api/investigations/{inv}")
    def get_investigation(inv: str):
        swarm_or_404(inv)
        return s.orch.get(inv)

    @app.get("/api/investigations/{inv}/events")
    async def events(inv: str, request: Request, after: int = -1):
        sw = swarm_or_404(inv)
        last = request.headers.get("last-event-id", "")
        start = int(last) if last.isdigit() else after

        async def stream():
            seq, done = start, False
            while not done and not await request.is_disconnected():
                done = sw.closed  # read before draining, so the events teardown wrote are still sent
                for e in s.ledger.events(inv):  # ponytail: copies the chain each poll; fine at demo scale
                    if e.seq > seq:
                        seq = e.seq
                        yield f"id: {e.seq}\nevent: {e.type}\ndata: {e.model_dump_json()}\n\n"
                if not done:
                    await asyncio.sleep(0.25)
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/requests/{request_id}")
    async def answer(request_id: str, body: Answer):
        try:
            await s.orch.answer(request_id, body.decision, body.by)
        except KeyError:
            raise HTTPException(404, f"no open request {request_id}") from None
        except ReviewError as e:
            raise HTTPException(409, str(e)) from None
        return {"request_id": request_id, "decision": body.decision}

    @app.post("/api/investigations/{inv}/review")
    async def review(inv: str, body: Review):
        swarm_or_404(inv)
        try:
            child = await s.orch.review(inv, body.decision, body.by, body.note, body.rejected_claims, body.insight_hash)
        except ReviewError as e:
            raise HTTPException(409, str(e)) from None
        return {"investigation_id": inv, "decision": body.decision, "child_id": child}

    @app.get("/api/agents")
    def agents():
        return s.market.scoreboard()

    def approver_or_403(by: str) -> None:
        if by not in s.orch.config.approvers:
            raise HTTPException(403, f"{by} is not an approver")

    @app.get("/api/investigations")
    def list_investigations():
        return [{k: g[k] for k in ("investigation_id", "state", "objective", "requester", "parent_id", "children",
                                   "consistency_check", "decision_hash", "insight_hash", "verdict")}
                for g in (s.orch.get(i) for i in s.orch.swarms)]

    @app.get("/api/investigations/{inv}/audit")
    def audit(inv: str):
        swarm_or_404(inv)
        checkpoints = [c for c in s.ledger.export_checkpoints() if c["investigation_id"] == inv]
        return {"investigation_id": inv, "verified": s.ledger.verify(inv),
                "checkpoints": [c | {"valid": s.ledger.verify_checkpoint(c)} for c in checkpoints],
                "events": [e.model_dump(mode="json") for e in s.ledger.events(inv)]}

    @app.get("/api/catalog")
    def catalog(q: str = ""):
        words = q.lower().split()

        def hit(obj) -> bool:
            text = json.dumps(obj.model_dump(mode="json")).lower()
            return all(w in text for w in words)
        return {"capabilities": [c.model_dump() for c in s.market.capabilities() if hit(c)],
                "agents": [c.model_dump() | {"quarantined": s.market.is_quarantined(c.agent_id)}
                           for c in s.market.registry.cards() if hit(c)]}

    @app.get("/api/capabilities/{capability}/candidates")
    def candidates(capability: str):
        if s.market.registry.capability(capability) is None:
            raise HTTPException(404, f"no capability {capability}")
        ctx = {"domain": s.settings["domain"], "llm_available": llm_available(s.llm)}
        return s.market.rank(capability, ctx).model_dump()

    @app.post("/api/agents/{agent_id}/reinstate")
    def reinstate(agent_id: str, body: Actor):
        approver_or_403(body.by)
        try:
            done = s.market.reinstate(agent_id, body.by, body.note)
        except KeyError:
            raise HTTPException(404, f"no agent {agent_id}") from None
        if not done:
            raise HTTPException(409, f"{agent_id} is not quarantined")
        return {"agent_id": agent_id, "reinstated": True}

    @app.post("/api/reset")
    def reset(body: Actor):
        approver_or_403(body.by)
        running = [i for i, sw in s.orch.swarms.items() if sw.state.value not in ("DISSOLVED", "HALTED")]
        if running:
            raise HTTPException(409, f"finish or dissolve these first: {', '.join(running)}")
        s.market.reset_scores(body.by)
        return {"reset": True}

    app.mount("/", StaticFiles(directory=ROOT / "frontend" / "dist", html=True))

    return app


def main() -> None:
    import uvicorn
    load_env()
    uvicorn.run(create_app(), host="0.0.0.0", port=int(os.getenv("APP_PORT", "8080")))


if __name__ == "__main__":
    main()
