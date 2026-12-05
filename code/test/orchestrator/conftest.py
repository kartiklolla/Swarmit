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
