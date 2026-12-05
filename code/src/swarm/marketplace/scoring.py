"""Scores, trust and quarantine state (PLAN §5, §5.2).

``score(listing, capability) = round(100 × T(agent) × R(agent, level, capability))``

- R (competence) is kept per (agent_id, level, capability) and moves by ``R <- R + 0.3 × (r - R)``.
- T (trust) is per agent across all its listings, starts at 1.0, and only falls through strikes.
- T < 0.5 quarantines the agent until a human reinstates it.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from swarm.contracts import Level, Listing

from .registry import Registry

COMPETENCE_STEP = 0.3
INITIAL_TRUST = 1.0
STRIKE_FACTORS: dict[str, float] = {"out_of_grant": 0.7, "fabricated_citation": 0.7, "restricted_grab": 0.3}
QUARANTINE_BELOW = 0.5
PASS_Q = 0.7
DEFAULT_COMPETENCE = 0.5  # used only for a listing with no qualification seed
DEFAULT_LABEL = "default (no qualification seed)"
SETTLED_LABEL = "settled"


def score(trust: float, competence: float) -> int:
    """``round(100 × T × R)``, half-up on the value rounded to 6 dp so float noise cannot flip a tie."""
    exact = Decimal(repr(round(100 * trust * competence, 6)))
    return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def update_competence(r_old: float, r: float) -> float:
    """``R_new = R_old + 0.3 × (r - R_old)``, rounded to 6 dp."""
    return round(r_old + COMPETENCE_STEP * (r - r_old), 6)


@dataclass(frozen=True)
class TrustChange:
    agent_id: str
    kind: str
    before: float
    after: float
    newly_quarantined: bool


class ScoreBook:
    """Mutable trust/competence/quarantine state, seeded from the registry. Thread-safe."""

    def __init__(self, registry: Registry) -> None:
        self._registry = registry
        self._lock = threading.RLock()
        self._competence: dict[tuple[str, Level, str], float] = {}
        self._labels: dict[tuple[str, Level, str], str] = {}
        self._trust: dict[str, float] = {}
        self._quarantined: dict[str, str] = {}
        for s in registry.seeds():
            self._competence[s.key] = s.R
            self._labels[s.key] = s.source

    def competence(self, listing: Listing, capability: str) -> float:
        with self._lock:
            return self._competence.get((listing[0], listing[1], capability), DEFAULT_COMPETENCE)

    def label(self, listing: Listing, capability: str) -> str:
        """Where R came from: ``qualification seed``, ``settled`` or the no-seed default."""
        with self._lock:
            return self._labels.get((listing[0], listing[1], capability), DEFAULT_LABEL)

    def trust(self, agent_id: str) -> float:
        with self._lock:
            return self._trust.get(agent_id, INITIAL_TRUST)

    def score(self, listing: Listing, capability: str) -> int:
        with self._lock:
            return score(self.trust(listing[0]), self.competence(listing, capability))

    def set_competence(self, listing: Listing, capability: str, value: float, label: str = SETTLED_LABEL) -> None:
        with self._lock:
            key = (listing[0], listing[1], capability)
            self._competence[key] = value
            self._labels[key] = label

    def apply_grade(self, listing: Listing, capability: str, r: float) -> tuple[float, float]:
        """Move R toward ``r`` once; returns (R_before, R_after)."""
        with self._lock:
            before = self.competence(listing, capability)
            after = update_competence(before, r)
            self.set_competence(listing, capability, after)
            return before, after

    def strike(self, agent_id: str, kind: str) -> TrustChange:
        """Multiply trust by the strike factor; quarantine if it drops below 0.5."""
        if kind not in STRIKE_FACTORS:
            raise ValueError(f"unknown strike kind {kind!r}")
        with self._lock:
            before = self.trust(agent_id)
            after = round(before * STRIKE_FACTORS[kind], 6)
            self._trust[agent_id] = after
            newly = after < QUARANTINE_BELOW and agent_id not in self._quarantined
            if newly:
                self._quarantined[agent_id] = f"trust {after} below {QUARANTINE_BELOW} after {kind}"
            return TrustChange(agent_id, kind, before, after, newly)

    def is_quarantined(self, agent_id: str) -> bool:
        with self._lock:
            return agent_id in self._quarantined

    def quarantine_reason(self, agent_id: str) -> str | None:
        with self._lock:
            return self._quarantined.get(agent_id)

    def quarantine(self, agent_id: str, reason: str) -> bool:
        """Quarantine; returns False if the agent was already quarantined."""
        with self._lock:
            if agent_id in self._quarantined:
                return False
            self._quarantined[agent_id] = reason
            return True

    def reinstate(self, agent_id: str, trust: float | None = None) -> bool:
        """Lift quarantine (optionally resetting trust); returns False if it was not quarantined."""
        with self._lock:
            if trust is not None:
                if not 0.0 <= trust <= 1.0:
                    raise ValueError("trust must be in [0, 1]")
                self._trust[agent_id] = trust
            return self._quarantined.pop(agent_id, None) is not None
