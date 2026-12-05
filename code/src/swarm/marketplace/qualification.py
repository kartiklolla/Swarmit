"""Qualification runner: turns build-time qualification grades into labelled seed competences (v1 D12).

P1 never runs agents itself; the caller supplies ``run(listing, task) -> Grade | float`` (P3's host plus
P4's qualification tasks at build time, a fake in tests). Task shape::

    {"task_id": str, "capability": str, ...anything run() needs}

Every listing of the task's capability runs every task for that capability, in sorted order, and its seed
R is the mean grade ``r``, labelled ``"qualification seed"``.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from swarm.contracts import Grade, Listing

from .registry import QUALIFICATION_SEED, Registry, Seed

RunFn = Callable[[Listing, Mapping], "Grade | float"]


def seed_from_grades(grades: Iterable[float]) -> float:
    """Mean of qualification grades, rounded to 6 dp; raises ValueError on an empty list."""
    gs = [float(g) for g in grades]
    if not gs:
        raise ValueError("no qualification grades")
    return round(sum(gs) / len(gs), 6)


class QualificationRunner:
    """Runs qualification tasks deterministically and produces ``Seed`` records."""

    def __init__(self, run: RunFn) -> None:
        self._run = run

    def run(self, registry: Registry, tasks: Iterable[Mapping]) -> list[Seed]:
        """Seeds for every listing whose capability has tasks, sorted by (agent_id, level, capability)."""
        by_cap: dict[str, list[Mapping]] = {}
        for t in sorted(tasks, key=lambda t: (t["capability"], t["task_id"])):
            by_cap.setdefault(t["capability"], []).append(t)
        seeds: list[Seed] = []
        for cap in sorted(by_cap):
            for listing in registry.listings(cap):
                grades = []
                for task in by_cap[cap]:
                    out = self._run(listing, task)
                    grades.append(out.r if isinstance(out, Grade) else float(out))
                seeds.append(Seed(agent_id=listing[0], level=listing[1], capability=cap,
                                  R=seed_from_grades(grades), source=QUALIFICATION_SEED))
        return sorted(seeds, key=lambda s: s.key)
