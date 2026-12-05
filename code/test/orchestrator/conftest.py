"""Fixtures for P2 tests. Fakes live in p2_fakes.py (prefixed so the module name can't clash with other parts)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))

from p2_fakes import FakeAudit, FakeGateway, FakeHost, FakeMarketplace, World  # noqa: E402


@pytest.fixture
def world():
    return World()


@pytest.fixture
def market(world):
    return FakeMarketplace(world)


@pytest.fixture
def audit():
    return FakeAudit()


@pytest.fixture
def gateway(world):
    return FakeGateway(world)


@pytest.fixture
def host(world):
    return FakeHost(world)


@pytest.fixture
def make_orch(market, audit, host, gateway):
    """make_orch(llm=..., **config) -> Orchestrator wired to the fakes."""
    from p2_fakes import ENTITY_INDEX, MockLLMPlanner, make_card

    from swarm.orchestrator import Orchestrator, OrchestratorConfig, OrchestratorDeps

    def _make(llm="mock", **cfg):
        deps = OrchestratorDeps(marketplace=market, audit=audit, host=host, gateway=gateway, cards=make_card,
                                llm=MockLLMPlanner() if llm == "mock" else llm, entity_index=ENTITY_INDEX)
        cfg.setdefault("approval_timeout_s", 1.0)
        return Orchestrator(deps, OrchestratorConfig(**cfg))
    return _make
