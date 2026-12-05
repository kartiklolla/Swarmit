"""Agent host: starts agents, passes their tool calls to the gateway, collects signed results.

SubprocessAgentHost (production, v1 D1/D2/D3/D8/D10):
  - every attempt is a fresh `python -I` child process with a minimal environment (no keys, no paths)
  - the gateway grant is opened here and stays here: the child only has its pipe, so the grant is bound
    to the pipe identity and a child cannot use anyone else's grant
  - safety kill after 10 s of the agent's own time (gateway/LLM time and interpreter start-up excluded;
    start-up has its own `startup_s` limit) -> AgentKilled;
    agent exception or any malformed output -> AgentCrashed
  - the child's Ed25519 public key is recorded and the result signature verified
  - emits `agent_spawned` (public key + code hash) and `agent_killed` audit events

InProcessAgentHost: same interface, no process boundary. For fast unit tests and debugging only.

Recovery (retry once, then swap) is the marketplace/orchestrator's job; the host just raises.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pydantic import ValidationError

from swarm.agents.base import ToolError
from swarm.agents.registry import REGISTRY, code_hash, load
from swarm.contracts import (AgentCard, AgentResult, Audit, Denied, Gateway, TaskEnvelope, sign_result,
                             verify_result)

SRC_DIR = str(Path(__file__).resolve().parents[2])  # .../code/src
BOOTSTRAP = "import sys; sys.path.insert(0, sys.argv[1]); from swarm.agents.runner import main; main()"
MAX_LINE = 64 * 1024 * 1024


class AgentFailure(Exception):
    def __init__(self, agent_id: str, attempt_id: str, detail: str):
        super().__init__(f"{agent_id} [{attempt_id}]: {detail}")
        self.agent_id, self.attempt_id, self.detail = agent_id, attempt_id, detail


class AgentKilled(AgentFailure):
    """The agent hung past the wall-clock safety limit and was killed."""


class AgentCrashed(AgentFailure):
    """The agent raised, exited early, broke protocol, or returned an unsigned/forged result."""


class UnknownAgent(AgentFailure):
    """No executor for this agent_id (e.g. a card-only agent was selected)."""


class _Hung(Exception):
    """Internal: the agent used up its own time without answering."""


def _minimal_env() -> dict[str, str]:
    env = {"PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0"}
    if os.name == "nt":  # Windows needs these for the interpreter and the OS random source
        for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PROGRAMDATA"):
            if os.environ.get(k):
                env[k] = os.environ[k]
    return env


def _serve(gateway: Gateway, grant_id: str, method: str, params: dict):
    """Run one request from an agent against the gateway. Returns (result, error)."""
    try:
        if method == "tool.call":
            return gateway.call(grant_id, params["tool"], params.get("args") or {}).model_dump(mode="json"), None
        if method == "llm":
            return gateway.llm(grant_id, params["messages"], params["schema"]), None
        if method == "request_access":
            return gateway.request_access(grant_id, params["resource"], params.get("reason", "")).model_dump(
                mode="json"), None
        return None, {"type": "error", "message": f"unknown method {method}"}
    except Denied as e:
        return None, {"type": "denied", "message": str(e)}
    except Exception as e:  # gateway/tool failure, e.g. no LLM key: the agent sees a clean error
        return None, {"type": "error", "message": f"{type(e).__name__}: {e}"}


class SubprocessAgentHost:
    def __init__(self, audit: Audit | None = None, registry: dict[str, str] | None = None,
                 kill_after_s: float = 10.0, python: str = sys.executable, startup_s: float = 30.0):
        self.audit, self.registry = audit, dict(registry or REGISTRY)
        self.kill_after_s, self.python, self.startup_s = kill_after_s, python, startup_s
        self.public_keys: dict[str, str] = {}  # attempt_id -> hex Ed25519 public key

    def _emit(self, env: TaskEnvelope, type_: str, payload: dict) -> None:
        if self.audit is not None:
            self.audit.emit(env.investigation_id, type_, "agent_host", payload)

    async def run(self, card: AgentCard, env: TaskEnvelope, gateway: Gateway) -> AgentResult:
        target = self.registry.get(card.agent_id)
        if target is None:
            raise UnknownAgent(card.agent_id, env.attempt_id, "no executor for this agent")
        grant_id = gateway.open_grant(env, card)
        knobs = card.levels[env.level].knobs if env.level in card.levels else {}

        proc = await asyncio.create_subprocess_exec(
            self.python, "-I", "-c", BOOTSTRAP, SRC_DIR, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=_minimal_env(), limit=MAX_LINE)
        stderr = bytearray()

        async def drain_stderr():
            while chunk := await proc.stderr.read(4096):
                if len(stderr) < 20_000:
                    stderr.extend(chunk)

        drain = asyncio.create_task(drain_stderr())
        try:
            return await self._converse(proc, card, env, gateway, grant_id, target, knobs)
        except _Hung as e:
            self._emit(env, "agent_killed", {"agent_id": card.agent_id, "attempt_id": env.attempt_id,
                                             "reason": str(e)})
            raise AgentKilled(card.agent_id, env.attempt_id, str(e)) from None
        except AgentCrashed as e:
            try:  # give the child a moment to finish writing its traceback, for the error detail
                await asyncio.wait_for(asyncio.shield(drain), 2)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
            if stderr:
                e.detail += "\n" + stderr.decode(errors="replace")[-2000:]
            raise
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
            drain.cancel()

    async def _converse(self, proc, card, env, gateway, grant_id, target, knobs) -> AgentResult:
        """The safety kill counts only the agent's own time (waiting for its next line). Time the gateway
        or LLM takes to answer is not the agent hanging, and the gateway's 2×SLA budget already caps it.
        Interpreter start-up (until `hello`) has its own limit, so a slow cold start does not eat the budget."""
        loop = asyncio.get_running_loop()
        own_time_left = self.kill_after_s

        def crash(detail: str) -> AgentCrashed:
            return AgentCrashed(card.agent_id, env.attempt_id, detail)

        async def send(msg: dict):
            try:
                proc.stdin.write(json.dumps(msg, ensure_ascii=False).encode() + b"\n")
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, RuntimeError):
                raise crash("agent closed its pipe") from None

        async def recv(startup: bool = False) -> dict:
            nonlocal own_time_left
            t0 = loop.time()
            limit = self.startup_s if startup else max(own_time_left, 0.001)
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), limit)
            except asyncio.TimeoutError:
                raise _Hung(f"agent did not start within {self.startup_s}s" if startup
                            else f"agent's own time over {self.kill_after_s}s") from None
            except (ValueError, asyncio.LimitOverrunError):
                raise crash("agent sent an oversized line") from None
            if not startup:
                own_time_left -= loop.time() - t0
            if not line:
                raise crash("agent exited without a result")
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                raise crash("agent broke the protocol") from None
            if not isinstance(msg, dict):
                raise crash("agent broke the protocol")
            return msg

        hello = await recv(startup=True)
        try:
            if hello.get("method") != "hello":
                raise ValueError
            pub = hello["params"]["public_key"]
            pub_bytes = bytes.fromhex(pub)
        except (KeyError, TypeError, ValueError):
            raise crash("agent did not say hello properly") from None
        self.public_keys[env.attempt_id] = pub
        self._emit(env, "agent_spawned", {"agent_id": card.agent_id, "attempt_id": env.attempt_id,
                                          "level": env.level, "public_key": pub, "code_hash": code_hash(target),
                                          "card_code_hash": card.code_hash, "pid": proc.pid})

        await send({"jsonrpc": "2.0", "id": 0, "method": "run",
                    "params": {"target": target, "envelope": env.model_dump(mode="json"), "knobs": knobs}})
        while True:
            msg = await recv()
            if msg.get("id") == 0:
                if "error" in msg:
                    err = msg["error"]
                    raise crash(err.get("message", "crash") if isinstance(err, dict) else "crash")
                try:
                    res = AgentResult.model_validate(msg.get("result"))
                    signed = verify_result(pub_bytes, res)
                except (ValidationError, TypeError, ValueError):
                    raise crash("agent returned a malformed result") from None
                if not signed:
                    raise crash("result signature invalid")
                return res
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            # Gateway and LLM calls are blocking: run them off the event loop so other agents keep going.
            result, error = await asyncio.to_thread(_serve, gateway, grant_id, str(msg.get("method", "")), params)
            await send({"jsonrpc": "2.0", "id": msg.get("id"), **({"error": error} if error else {"result": result})})


class _DirectClient:
    def __init__(self, gateway: Gateway, grant_id: str):
        self.gateway, self.grant_id = gateway, grant_id

    def _do(self, method: str, params: dict):
        result, error = _serve(self.gateway, self.grant_id, method, params)
        if error:
            raise (Denied if error["type"] == "denied" else ToolError)(error["message"])
        return result

    def call(self, tool, args):
        from swarm.contracts import ToolResult
        return ToolResult.model_validate(self._do("tool.call", {"tool": tool, "args": args}))

    def llm(self, messages, schema):
        return self._do("llm", {"messages": messages, "schema": schema})

    def request_access(self, resource, reason):
        return self._do("request_access", {"resource": resource, "reason": reason})


class InProcessAgentHost:
    """Runs the agent in this process (no isolation). Tests and debugging only."""

    def __init__(self, registry: dict[str, str] | None = None):
        self.registry = dict(registry or REGISTRY)
        self.public_keys: dict[str, str] = {}

    async def run(self, card: AgentCard, env: TaskEnvelope, gateway: Gateway) -> AgentResult:
        return self.run_sync(card, env, gateway)

    def run_sync(self, card: AgentCard, env: TaskEnvelope, gateway: Gateway) -> AgentResult:
        target = self.registry.get(card.agent_id)
        if target is None:
            raise UnknownAgent(card.agent_id, env.attempt_id, "no executor for this agent")
        grant_id = gateway.open_grant(env, card)
        knobs = card.levels[env.level].knobs if env.level in card.levels else {}
        key = Ed25519PrivateKey.generate()
        self.public_keys[env.attempt_id] = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        res = load(target)(env, _DirectClient(gateway, grant_id), knobs).execute()
        res.signature = sign_result(key, res)
        return res
