"""Blackboard (PLAN §4.4): the swarm's shared memory, a typed multiset.

Agents never talk to each other directly. A finished agent posts typed artifacts ("contract_findings",
"vendor_ref", ...) and claims here; the next agent receives the artifacts of the types it consumes.
Reads come back sorted by producer, not by finish time, so the same run always feeds agents the same inputs.
"""
from __future__ import annotations

from fnmatch import fnmatchcase

from swarm.contracts import Claim


class Blackboard:
    def __init__(self):
        self._items: dict[str, list[tuple[str, int, dict]]] = {}   # type -> [(producer, index, item)]
        self.claims: dict[str, dict] = {}                           # claim_id -> claim + provenance

    def post(self, type_: str, items: list[dict], producer: str) -> None:
        bucket = self._items.setdefault(type_, [])
        bucket.extend((producer, i, dict(item)) for i, item in enumerate(items))
        bucket.sort(key=lambda x: (x[0], x[1]))

    def get(self, type_: str) -> list[dict]:
        return [item for _, _, item in self._items.get(type_, [])]

    def types(self) -> list[str]:
        return sorted(t for t, v in self._items.items() if v)

    def matching(self, pattern: str) -> dict[str, list[dict]]:
        """Exact type or wildcard ('*_findings') -> {type: items}."""
        return {t: self.get(t) for t in self.types() if fnmatchcase(t, pattern)}

    def add_claims(self, claims: list[Claim], *, agent_id: str, task_id: str, capability: str) -> list[str]:
        ids = []
        for c in claims:
            self.claims[c.claim_id] = {**c.model_dump(), "agent_id": agent_id, "task_id": task_id,
                                       "capability": capability}
            ids.append(c.claim_id)
        return ids

    def retract(self, producer: str) -> None:
        """Remove everything a producer posted (used before a dirty re-run replaces it)."""
        for t in self._items:
            self._items[t] = [x for x in self._items[t] if x[0] != producer]
        self.claims = {k: v for k, v in self.claims.items() if v["task_id"] != producer}

    def all_claims(self) -> list[dict]:
        return [self.claims[k] for k in sorted(self.claims)]
