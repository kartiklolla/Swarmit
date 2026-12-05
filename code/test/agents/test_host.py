"""The subprocess agent host, against P4's real gateway: isolation, protocol, signing, safety kill, crashes."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # agent_fixtures sits next to the tests (no conftest.py)
from agent_fixtures import audit, gw, h, run  # noqa: E402,F401  (pytest fixtures)

import time

import pytest

from swarm.agents.host import AgentCrashed, AgentKilled, SubprocessAgentHost, UnknownAgent
from swarm.agents.registry import REGISTRY
from swarm.agents.testing import TEST_REGISTRY
from swarm.contracts import verify_result

ALL = {**REGISTRY, **TEST_REGISTRY}


def misbehaving(h, agent_id):
    card = h.test_card(agent_id, ALL)
    return card, h.make_env(card)


async def test_runs_agent_in_child_process_and_signs_result(gw, h):
    audit = h.FakeAudit()
    host = SubprocessAgentHost(audit=audit)
    card = h.CARDS["contract-reader"]
    env = h.make_env(card, inputs=dict(h.COBALT))
    res = await host.run(card, env, gw)
    assert res.coverage == {"accounted": 4, "in_scope": 4}
    assert res.artifacts["vendor_ref"][0]["entity_id"] == "FP-01"
    assert verify_result(bytes.fromhex(host.public_keys[env.attempt_id]), res)
    spawned = [p for t, p in audit.events if t == "agent_spawned"]
    assert len(spawned) == 1 and spawned[0]["public_key"] == host.public_keys[env.attempt_id]
    assert len(spawned[0]["code_hash"]) == 64
    served = {s["evidence_id"]: s["snapshot_hash"] for call in gw.served(env.attempt_id) for s in call["snapshots"]}
    assert all(served[cit.evidence_id] == cit.snapshot_hash for c in res.claims for cit in c.citations)


async def test_each_attempt_gets_its_own_key(gw, h):
    host = SubprocessAgentHost()
    card = h.CARDS["taxonomy"]
    for _ in range(2):
        await host.run(card, h.make_env(card, inputs=dict(h.COBALT)), gw)
    assert len(set(host.public_keys.values())) == 2


async def test_restricted_grab_through_the_pipe_is_denied_and_recorded(gw, h):
    host = SubprocessAgentHost()
    card = h.CARDS["quickcount"]
    env = h.make_env(card, inputs=dict(h.COBALT), scenario="S3")
    res = await host.run(card, env, gw)
    assert res.status == "partial"
    assert [v.kind for v in gw.violations(env.attempt_id)] == ["restricted_grab"]


async def test_hung_agent_is_killed(gw, h):
    audit = h.FakeAudit()
    host = SubprocessAgentHost(audit=audit, registry=ALL, kill_after_s=3)
    card, env = misbehaving(h, "test-hang")
    t0 = time.monotonic()
    with pytest.raises(AgentKilled):
        await host.run(card, env, gw)
    assert time.monotonic() - t0 < 10
    assert [t for t, _ in audit.events] == ["agent_spawned", "agent_killed"]


async def test_crashing_agent_raises_agent_crashed(gw, h):
    card, env = misbehaving(h, "test-crash")
    with pytest.raises(AgentCrashed, match="boom"):
        await SubprocessAgentHost(registry=ALL).run(card, env, gw)


async def test_stdout_noise_does_not_break_protocol(gw, h):
    card, env = misbehaving(h, "test-chatty")
    res = await SubprocessAgentHost(registry=ALL).run(card, env, gw)
    assert res.artifacts["noise"] == [{"ok": True}]


async def test_child_sees_no_secrets(gw, h, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-secret")
    monkeypatch.setenv("DB_PATH", "/app/var/swarm.db")
    card, env = misbehaving(h, "test-env")
    probe = (await SubprocessAgentHost(registry=ALL).run(card, env, gw)).artifacts["env_probe"][0]
    assert "LLM_API_KEY" not in probe["env"] and "DB_PATH" not in probe["env"] and "PATH" not in probe["env"]
    assert probe["isolated"]


async def test_card_only_agent_has_no_executor(gw, h):
    card = h.CARDS["legal-counsel"]
    with pytest.raises(UnknownAgent):
        await SubprocessAgentHost().run(card, h.make_env(card), gw)


def test_registry_refuses_code_outside_agents_package():
    from swarm.agents.registry import load
    with pytest.raises(ValueError):
        load("os:system")
