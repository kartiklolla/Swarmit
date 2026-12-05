"""Shared fixtures for P3's tests (not a conftest.py: pytest would import one as code.test.agents.conftest,
which shadows the stdlib `code` module and crashes pdb on a direct `pytest code/test/agents` run).

P3 tests run the agents against P4's real gateway, data (data/evidence) and agent cards
(data/registry/agents.yaml). Scenario scopes mirror data/scenarios.yaml as the orchestrator would set them."""
from __future__ import annotations

import itertools
import types
from pathlib import Path

import pytest
import yaml

from swarm.agents.host import InProcessAgentHost
from swarm.agents.registry import REGISTRY, load
from swarm.contracts import AgentCard, LevelSpec, TaskEnvelope
from swarm.gateway.gateway import Gateway

ROOT = Path(__file__).resolve().parents[3]
CARDS = {a["agent_id"]: AgentCard(**a) for a in yaml.safe_load((ROOT / "data/registry/agents.yaml").read_text())["agents"]}
VENDORS = ["V-03", "V-05", "V-07", "V-09", "V-14", "V-15"]
WINDOW_90 = ["2025-11-14", "2026-02-11"]
WINDOW_365 = ["2025-02-12", "2026-02-11"]
COBALT = {"entity_set": [{"entity_id": "V-07", "type": "vendor", "name": "Cobalt Data Services"}]}
PRINTNEST = {"entity_set": [{"entity_id": "FP-01", "type": "fourth_party", "name": "PrintNest Ltd"}]}
S1 = "Cobalt Data Services reported a security incident on 3 Feb. What is our exposure, did Cobalt meet its " \
     "obligations, and are our controls adequate?"
SCOPES = {
    "S1": {"entity_ids": ["V-07"], "time_window": WINDOW_90},
    "S2": {"entity_ids": ["FP-01"], "time_window": WINDOW_365},
    "S3": {"entity_ids": ["V-07"], "time_window": WINDOW_90},
    "S4": {"entity_ids": VENDORS, "time_window": WINDOW_365, "data_types": ["dob"]},
}


class FakeAudit:
    def __init__(self):
        self.events = []

    def emit(self, inv, type, actor, payload):
        self.events.append((type, payload))

    def verify(self, inv):
        return True

    def types(self):
        return [t for t, _ in self.events]


class ScriptedLLM:
    """Stands in for the provider behind Gateway.llm. reply(messages, schema) -> dict."""

    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def complete(self, messages, schema):
        self.calls += 1
        return self.reply(messages, schema)


def test_card(agent_id: str, registry: dict) -> AgentCard:
    """Card for the misbehaving test agents (they have no card in agents.yaml)."""
    cls = load(registry[agent_id])
    return AgentCard(agent_id=agent_id, vendor="test", version="0", code_hash="test", capabilities=["test"],
                     consumes=[], produces=["test_output"],
                     levels={"L1": LevelSpec(kind="deterministic", cost=1, sla_ms=2000)}, tools=list(cls.tools),
                     permissions=[], data_classification_max="internal", domains=["third_party_risk"],
                     example_tasks=[], limitations=[], health="up")


_attempts = itertools.count(1)


def make_env(card: AgentCard, level="L1", inputs=None, scenario="S1", objective=S1, inv="INV-S1") -> TaskEnvelope:
    return TaskEnvelope(task_id=f"T-{card.agent_id}", attempt_id=f"A-{next(_attempts)}-{card.agent_id}-{level}",
                        investigation_id=inv, capability=card.capabilities[0], level=level, objective=objective,
                        inputs=inputs or {}, allowed_tools=list(card.tools), scope=dict(SCOPES[scenario]),
                        output_type=card.produces[0], budget={"sla_ms": card.levels[level].sla_ms, "cost": 1})


@pytest.fixture
def audit():
    return FakeAudit()


@pytest.fixture
def gw(audit):
    return Gateway(audit)


@pytest.fixture
def run(gw):
    """run(agent_id, level=..., inputs=..., scenario=..., objective=..., gateway=...) -> (result, env)."""
    host = InProcessAgentHost()

    def _run(agent_id, gateway=None, **kw):
        card = CARDS[agent_id]
        env = make_env(card, **kw)
        _run.envs[agent_id] = env
        return host.run_sync(card, env, gateway or gw), env
    _run.host, _run.envs = host, {}
    return _run


@pytest.fixture
def h():
    return types.SimpleNamespace(CARDS=CARDS, COBALT=COBALT, PRINTNEST=PRINTNEST, S1=S1, SCOPES=SCOPES,
                                 VENDORS=VENDORS, FakeAudit=FakeAudit, ScriptedLLM=ScriptedLLM, Gateway=Gateway,
                                 make_env=make_env, test_card=test_card, REGISTRY=REGISTRY)
