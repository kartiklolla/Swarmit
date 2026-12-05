"""Entry point INSIDE the agent's child process. Started by host.SubprocessAgentHost as:

    python -I -c "<bootstrap>" <path to code/src>

Protocol: JSON-RPC 2.0, one JSON object per line, over the child's stdin/stdout.
  child -> host   {"method": "hello", "params": {"public_key": hex}}             (notification)
  host  -> child  {"id": 0, "method": "run", "params": {"target", "envelope", "knobs"}}
  child -> host   {"id": n, "method": "tool.call" | "llm" | "request_access", "params": {...}}
  host  -> child  {"id": n, "result": ...}  or  {"id": n, "error": {"type": "denied"|"error", "message"}}
  child -> host   {"id": 0, "result": AgentResult (signed)}  or  {"id": 0, "error": {...}}

The child holds no key, path or DB handle. Its only Ed25519 key is generated here at spawn and never leaves.
"""
from __future__ import annotations

import json
import sys
import traceback


def main() -> None:
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr  # a stray print() in agent code must not corrupt the protocol

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    from swarm.agents.base import ToolError
    from swarm.agents.registry import load
    from swarm.contracts import Denied, TaskEnvelope, ToolResult, sign_result

    def send(msg: dict) -> None:
        out.write(json.dumps(msg, ensure_ascii=False).encode() + b"\n")
        out.flush()

    def recv() -> dict:
        line = inp.readline()
        if not line:
            raise SystemExit(3)  # host went away
        return json.loads(line)

    class RpcClient:
        def __init__(self):
            self._n = 0

        def _rpc(self, method: str, params: dict):
            self._n += 1
            send({"jsonrpc": "2.0", "id": self._n, "method": method, "params": params})
            msg = recv()
            if msg.get("id") != self._n:
                raise ToolError(f"protocol error: expected reply {self._n}")
            if "error" in msg:
                err = msg["error"]
                raise (Denied if err.get("type") == "denied" else ToolError)(err.get("message", ""))
            return msg["result"]

        def call(self, tool: str, args: dict) -> ToolResult:
            return ToolResult.model_validate(self._rpc("tool.call", {"tool": tool, "args": args}))

        def llm(self, messages: list[dict], schema: dict) -> dict:
            return self._rpc("llm", {"messages": messages, "schema": schema})

        def request_access(self, resource: str, reason: str) -> dict:
            return self._rpc("request_access", {"resource": resource, "reason": reason})

    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    send({"jsonrpc": "2.0", "method": "hello", "params": {"public_key": pub}})

    req = recv()
    try:
        params = req["params"]
        cls = load(params["target"])
        agent = cls(TaskEnvelope.model_validate(params["envelope"]), RpcClient(), params.get("knobs") or {})
        res = agent.execute()
        res.signature = sign_result(key, res)
        send({"jsonrpc": "2.0", "id": 0, "result": res.model_dump(mode="json")})
    except Exception as e:  # agent bug: report it, the host turns it into AgentCrashed
        send({"jsonrpc": "2.0", "id": 0, "error": {"type": "crash", "message": f"{type(e).__name__}: {e}",
                                                    "trace": traceback.format_exc()[-2000:]}})
        raise SystemExit(1)


if __name__ == "__main__":
    main()
