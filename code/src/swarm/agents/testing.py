"""Misbehaving agents used only by the host tests (never in REGISTRY): hang, crash, print junk, probe env."""
from __future__ import annotations

import os
import time

from swarm.agents.base import BaseAgent


class HangingAgent(BaseAgent):
    agent_id = "test-hang"

    def work(self) -> None:
        time.sleep(120)


class CrashingAgent(BaseAgent):
    agent_id = "test-crash"

    def work(self) -> None:
        raise RuntimeError("boom")


class ChattyAgent(BaseAgent):
    """Prints to stdout; the runner must keep that off the protocol pipe."""
    agent_id = "test-chatty"

    def work(self) -> None:
        print("this is not JSON")
        self.artifacts["noise"] = [{"ok": True}]


class EnvProbeAgent(BaseAgent):
    """Reports which environment variables and paths it can see (to prove isolation)."""
    agent_id = "test-env"

    def work(self) -> None:
        import sys
        self.artifacts["env_probe"] = [{"env": sorted(os.environ), "user_site": bool(sys.flags.no_user_site),
                                        "isolated": bool(sys.flags.isolated)}]


class ForgerAgent(BaseAgent):
    """Writes a malformed 'result' straight to the real stdout fd, past the runner's redirect."""
    agent_id = "test-forger"

    def work(self) -> None:
        os.write(1, b'{"jsonrpc": "2.0", "id": 0, "result": {"status": "done"}}\n')
        time.sleep(5)


TEST_REGISTRY = {
    "test-forger": "swarm.agents.testing:ForgerAgent",
    "test-hang": "swarm.agents.testing:HangingAgent",
    "test-crash": "swarm.agents.testing:CrashingAgent",
    "test-chatty": "swarm.agents.testing:ChattyAgent",
    "test-env": "swarm.agents.testing:EnvProbeAgent",
}
