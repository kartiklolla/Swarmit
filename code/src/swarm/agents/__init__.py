"""Part 3: agents and the agent host (docs/PLAN.md §10.3, §11.2). See README.md in this folder."""
from swarm.agents.base import BaseAgent, ToolError
from swarm.agents.host import (AgentCrashed, AgentFailure, AgentKilled, InProcessAgentHost, SubprocessAgentHost,
                               UnknownAgent)
from swarm.agents.registry import REGISTRY, code_hash, describe_agents

__all__ = ["BaseAgent", "ToolError", "SubprocessAgentHost", "InProcessAgentHost", "AgentFailure", "AgentKilled",
           "AgentCrashed", "UnknownAgent", "REGISTRY", "code_hash", "describe_agents"]
