import pytest

from swarm.contracts import Grade
from swarm.marketplace import QUALIFICATION_SEED, MarketplaceService, QualificationRunner, Registry, seed_from_grades

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)


def test_seed_from_grades():
    assert seed_from_grades([1, 0.5, 0.75]) == 0.75
    with pytest.raises(ValueError):
        seed_from_grades([])


def test_runner_produces_labelled_seeds_deterministically(mk):
    calls = []

    def run(listing, task):
        calls.append((listing, task["task_id"]))
        base = {"L1": 0.6, "L2": 0.8, "L3": 1.0}[listing[1]]
        return Grade(S=1, G=1, C=base, f=1, q=base, r=base) if task["task_id"] == "q1" else base - 0.2

    tasks = [{"task_id": "q2", "capability": "exposure.count"}, {"task_id": "q1", "capability": "exposure.count"}]
    seeds = QualificationRunner(run).run(mk.registry(), tasks)
    assert [(s.agent_id, s.level, s.R) for s in seeds] == [
        ("ExposureCalc", "L1", 0.5), ("ExposureCalc", "L2", 0.7), ("ExposureCalc", "L3", 0.9),
        ("QuickCount", "L1", 0.5)]
    assert all(s.source == QUALIFICATION_SEED for s in seeds)
    assert calls[:2] == [(("ExposureCalc", "L1"), "q1"), (("ExposureCalc", "L1"), "q2")]

    reg = Registry(mk.caps, mk.roster(), seeds)
    row = next(r for r in MarketplaceService(reg).scoreboard() if r["agent_id"] == "QuickCount")
    assert row["score"] == 50 and row["competence_label"] == QUALIFICATION_SEED
