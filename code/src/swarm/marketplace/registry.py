"""Marketplace registry: capabilities, agent cards, level specs, access policy and seeds (PLAN §3, §10.3).

The registry is static catalogue data. Mutable marketplace state (trust, competence, quarantine) lives in
``scoring.ScoreBook``; the only mutable registry field is the health override set by ``set_health``.

``Registry.from_registry_dir(path)`` reads P4's ``data/registry/`` files (``capabilities.yaml``,
``agents.yaml``, ``seed_scores.yaml``, ``access.yaml``). ``Registry.from_dict`` and ``Registry.from_files``
accept documents with any of these keys::

    {
      "capabilities": [ {Capability fields, "coverage": rule}, ... ]   # or {cap_id: {fields without id}}
      "agents":       [ {AgentCard fields}, ... ]                  # or {agent_id: {fields without agent_id}}
      "levels":       {agent_id: {"L1": {LevelSpec fields}, ...}}  # optional; merged into the cards
      "seeds":        [ seed, ... ]                                # optional, see below
      "seed_scores":  {agent_id: {"L1": R, "L2": R, ...}}          # optional; P4's seed_scores.yaml shape
      "access":       {"classes": [...], "grantable": [...], "escalation": {cls: rule | null}}
      "domain":       str                                          # optional; default selection domain
    }

A file whose top level is a bare ``seed_scores`` or ``access`` mapping (as P4 ships them), a list of cards,
or a single card is recognised too. Any other document raises ValueError rather than being skipped.

Coverage rule per capability (P4 ``capabilities.yaml``): ``none`` (C = 1), ``scope_count``
(C = accounted / gateway ``total_in_scope``) or a list of item names (C = items found / len(items)).
Absent means "scope_count if the gateway reports a scope, else 1".

Access policy: ``classes`` is ordered least to most sensitive. A card's ``data_classification_max`` is
usable when it is grantable to a swarm, or has a non-null escalation rule (reachable only through a
human-approved ``request_access``). ``null`` escalation means never grantable, so the agent is ineligible.

A seed is ``{"agent_id": str, "level": "L1"|"L2"|"L3", "capability": str}`` plus exactly one of
``"R": float in [0, 1]``, ``"score": int 0..100`` (read as R = score / 100) or ``"grades": [float, ...]``
(R = mean of qualification grades). An optional ``"source"`` label defaults to ``"qualification seed"``.
In the ``seed_scores`` shape the capability is the card's only capability.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from swarm.contracts import AgentCard, Capability, Level, LevelSpec, Listing

LEVELS: tuple[Level, ...] = ("L1", "L2", "L3")
QUALIFICATION_SEED = "qualification seed"
REGISTRY_FILES = ("capabilities.yaml", "agents.yaml", "seed_scores.yaml", "access.yaml")
COVERAGE_RULES = ("none", "scope_count")

# PLAN §8 / §10.2 defaults, used until an access policy is loaded.
DEFAULT_ACCESS: dict = {
    "classes": ["public", "internal", "restricted-pii", "restricted-privileged"],
    "grantable": ["public", "internal"],
    "escalation": {},
}
_DOC_KEYS = ("capabilities", "agents", "levels", "seeds", "seed_scores", "access")


def seed_from_grades(grades: Iterable[float]) -> float:
    """Mean of qualification grades, rounded to 6 dp; raises ValueError on an empty list."""
    gs = [float(g) for g in grades]
    if not gs:
        raise ValueError("no qualification grades")
    return round(sum(gs) / len(gs), 6)


def level_rank(level: str) -> int:
    """Position of a level in L1 < L2 < L3; raises ValueError for anything else."""
    if level not in LEVELS:
        raise ValueError(f"unknown level {level!r}")
    return LEVELS.index(level)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Seed:
    """Starting competence R for one (agent_id, level, capability), labelled with where it came from."""
    agent_id: str
    level: Level
    capability: str
    R: float
    source: str = QUALIFICATION_SEED

    @property
    def key(self) -> tuple[str, Level, str]:
        return (self.agent_id, self.level, self.capability)

    @classmethod
    def from_dict(cls, d: Mapping) -> Seed:
        """Parse the seed shape documented in the module docstring."""
        given = [k for k in ("R", "score", "grades") if k in d]
        if len(given) != 1:
            raise ValueError(f"seed {dict(d)!r} needs exactly one of R, score, grades")
        if "R" in d:
            r = float(d["R"])
        elif "score" in d:
            r = float(d["score"]) / 100
        else:
            r = seed_from_grades(d["grades"])
        if not 0.0 <= r <= 1.0:
            raise ValueError(f"seed R {r} outside [0, 1]")
        return cls(agent_id=d["agent_id"], level=d["level"], capability=d["capability"], R=round(r, 6),
                   source=d.get("source", QUALIFICATION_SEED))


class Registry:
    """Catalogue of capabilities and agent cards, with access policy and seeds per listing."""

    def __init__(self, capabilities: Iterable[Capability] = (), cards: Iterable[AgentCard] = (),
                 seeds: Iterable[Seed] = (), access: Mapping | None = None,
                 coverage: Mapping[str, str | list[str]] | None = None) -> None:
        self._capabilities: dict[str, Capability] = {}
        self._coverage: dict[str, str | list[str]] = {}
        self._cards: dict[str, AgentCard] = {}
        self._seeds: dict[tuple[str, Level, str], Seed] = {}
        self._health: dict[str, str] = {}
        self.domain: str | None = None  # P4 capabilities.yaml top-level "domain"; default for ctx["domain"]
        self.set_access(access or DEFAULT_ACCESS)
        for c in capabilities:
            self.add_capability(c)
        for cap_id, rule in (coverage or {}).items():
            self.set_coverage(cap_id, rule)
        for card in cards:
            self.add_card(card)
        for s in seeds:
            self.add_seed(s)

    # ── construction ────────────────────────────────────────────────────────

    def add_capability(self, capability: Capability, coverage: str | list[str] | None = None) -> None:
        """Register a capability (optionally with its coverage rule); ids must be unique."""
        if capability.id in self._capabilities:
            raise ValueError(f"duplicate capability {capability.id}")
        self._capabilities[capability.id] = capability
        if coverage is not None:
            self.set_coverage(capability.id, coverage)

    def set_coverage(self, capability_id: str, rule: str | list[str]) -> None:
        """Set how C is computed for a capability: ``none``, ``scope_count`` or a list of item names."""
        if capability_id not in self._capabilities:
            raise ValueError(f"coverage rule for unknown capability {capability_id}")
        if isinstance(rule, str):
            if rule not in COVERAGE_RULES:
                raise ValueError(f"{capability_id}: coverage must be one of {COVERAGE_RULES} or a list")
        elif not (isinstance(rule, list) and rule and all(isinstance(i, str) for i in rule)):
            raise ValueError(f"{capability_id}: coverage item list must be non-empty strings")
        self._coverage[capability_id] = rule

    def set_access(self, access: Mapping) -> None:
        """Install the data-class access policy (P4 ``access.yaml`` shape, see module docstring)."""
        classes = list(access.get("classes") or [])
        grantable = list(access.get("grantable") or [])
        escalation = dict(access.get("escalation") or {})
        if not classes or len(set(classes)) != len(classes):
            raise ValueError("access.classes must be a non-empty list without duplicates")
        unknown = (set(grantable) | set(escalation)) - set(classes)
        if unknown:
            raise ValueError(f"access policy names unknown classes {sorted(unknown)}")
        self._access = {"classes": classes, "grantable": grantable, "escalation": escalation}

    def add_card(self, card: AgentCard) -> None:
        """Register an agent card; agent ids must be unique and levels valid."""
        if card.agent_id in self._cards:
            raise ValueError(f"duplicate agent {card.agent_id}")
        for level in card.levels:
            level_rank(level)
        self._cards[card.agent_id] = card

    def add_seed(self, seed: Seed) -> None:
        """Register a seed; the listing must exist and offer the capability."""
        problem = self.listing_problem((seed.agent_id, seed.level), seed.capability)
        if problem:
            raise ValueError(f"seed for {seed.agent_id} {seed.level} on {seed.capability}: {problem}")
        self._seeds[seed.key] = seed

    @classmethod
    def from_dict(cls, data: Mapping) -> Registry:
        """Build from one document in the module-docstring shape."""
        reg = cls()
        reg._load_document(data)
        return reg

    @classmethod
    def from_registry_dir(cls, path: str | Path) -> Registry:
        """Build from P4's ``data/registry/`` directory; only the files in ``REGISTRY_FILES`` are read."""
        root = Path(path)
        for required in REGISTRY_FILES[:2]:
            if not (root / required).is_file():
                raise FileNotFoundError(root / required)
        return cls.from_files(*(root / f for f in REGISTRY_FILES if (root / f).is_file()))

    @classmethod
    def from_files(cls, *paths: str | Path) -> Registry:
        """Build from YAML/JSON files or directories of them (read in sorted order), merged into one."""
        merged: dict[str, list | dict] = {"capabilities": [], "agents": [], "levels": {}, "seeds": [],
                                          "seed_scores": {}, "access": {}, "domain": None}
        for p in paths:
            for doc in _read_documents(Path(p)):
                for key in ("capabilities", "agents", "seeds"):
                    if key in doc:
                        merged[key].extend(_items(doc[key], "agent_id" if key == "agents" else "id"))
                for agent_id, levels in (doc.get("levels") or {}).items():
                    merged["levels"].setdefault(agent_id, {}).update(levels)
                merged["seed_scores"].update(doc.get("seed_scores") or {})
                merged["access"].update(doc.get("access") or {})
                if doc.get("domain"):
                    if merged["domain"] not in (None, doc["domain"]):
                        raise ValueError(f"conflicting registry domains {merged['domain']} and {doc['domain']}")
                    merged["domain"] = doc["domain"]
        return cls.from_dict(merged)

    def _load_document(self, data: Mapping) -> None:
        if data.get("domain"):
            self.domain = str(data["domain"])
        if data.get("access"):
            self.set_access(data["access"])
        level_overrides: Mapping = data.get("levels") or {}
        for c in _items(data.get("capabilities") or [], "id"):
            if isinstance(c, Capability):
                self.add_capability(c)
            else:
                self.add_capability(Capability.model_validate(c), c.get("coverage"))
        for raw in _items(data.get("agents") or [], "agent_id"):
            body = raw.model_dump() if isinstance(raw, AgentCard) else dict(raw)
            extra = level_overrides.get(body["agent_id"])
            if extra:
                body["levels"] = {**body.get("levels", {}), **extra}
            self.add_card(AgentCard.model_validate(body))
        unknown = set(level_overrides) - set(self._cards)
        if unknown:
            raise ValueError(f"level specs for unknown agents: {sorted(unknown)}")
        for s in data.get("seeds") or []:
            self.add_seed(s if isinstance(s, Seed) else Seed.from_dict(s))
        for agent_id, per_level in (data.get("seed_scores") or {}).items():
            caps = self.card(agent_id).capabilities if self.has_agent(agent_id) else []
            if len(caps) != 1:
                raise ValueError(f"seed_scores for {agent_id}: need exactly one capability on its card, "
                                 f"found {len(caps)}; use the explicit seeds list instead")
            for level, r in per_level.items():
                self.add_seed(Seed.from_dict({"agent_id": agent_id, "level": level, "capability": caps[0],
                                              "R": r}))

    # ── queries ─────────────────────────────────────────────────────────────

    def capabilities(self) -> list[Capability]:
        """All capabilities sorted by id."""
        return [self._capabilities[k] for k in sorted(self._capabilities)]

    def capability(self, capability_id: str) -> Capability | None:
        return self._capabilities.get(capability_id)

    def coverage_rule(self, capability_id: str) -> str | list[str] | None:
        """The capability's coverage rule, or None when the data gives none."""
        return self._coverage.get(capability_id)

    def cards(self) -> list[AgentCard]:
        """All cards sorted by agent id."""
        return [self._cards[k] for k in sorted(self._cards)]

    def card(self, agent_id: str) -> AgentCard:
        """The card for ``agent_id``; raises KeyError if unknown."""
        if agent_id not in self._cards:
            raise KeyError(f"unknown agent {agent_id}")
        return self._cards[agent_id]

    def has_agent(self, agent_id: str) -> bool:
        return agent_id in self._cards

    def listings(self, capability_id: str) -> list[Listing]:
        """Every (agent_id, level) offering the capability, sorted by agent id then level."""
        out: list[Listing] = []
        for agent_id in sorted(self._cards):
            card = self._cards[agent_id]
            if capability_id in card.capabilities:
                out.extend((agent_id, lv) for lv in sorted(card.levels, key=level_rank))
        return out

    def listing_problem(self, listing: Listing, capability_id: str) -> str | None:
        """Why ``listing`` is not a listing for the capability, or None if it is."""
        agent_id, level = listing
        card = self._cards.get(agent_id)
        if card is None:
            return f"unknown agent {agent_id}"
        if level not in card.levels:
            return f"{agent_id} does not offer {level}"
        if capability_id not in card.capabilities:
            return f"{agent_id} does not list {capability_id}"
        return None

    def level_spec(self, listing: Listing) -> LevelSpec:
        agent_id, level = listing
        spec = self.card(agent_id).levels.get(level)
        if spec is None:
            raise KeyError(f"{agent_id} has no level {level}")
        return spec

    def next_level(self, listing: Listing) -> Listing | None:
        """The agent's next higher level it actually offers, or None."""
        agent_id, level = listing
        higher = [lv for lv in self.card(agent_id).levels if level_rank(lv) > level_rank(level)]
        return (agent_id, min(higher, key=level_rank)) if higher else None

    def seed(self, agent_id: str, level: Level, capability_id: str) -> Seed | None:
        return self._seeds.get((agent_id, level, capability_id))

    def seeds(self) -> list[Seed]:
        return [self._seeds[k] for k in sorted(self._seeds)]

    def data_class_problem(self, needed: str, clearance: str | None = None) -> str | None:
        """Why an agent needing ``needed`` data cannot be used (a short sentence), or None if it can.

        ``clearance`` is an optional per-task extra clearance (``ctx["data_clearance"]``): it also covers
        every class at or below it in ``access.classes``.
        """
        classes, grantable, esc = self._access["classes"], self._access["grantable"], self._access["escalation"]
        if needed not in classes:
            return f"Uses an unknown data class ({needed})."
        if needed in grantable or esc.get(needed):
            return None
        if clearance in classes and classes.index(needed) <= classes.index(clearance):
            return None
        if needed in esc:
            return f"Needs {needed} data, which is never granted to a swarm."
        return f"Needs {needed} data; swarms are granted only {', '.join(grantable)}."

    def health(self, agent_id: str) -> str:
        """Current health: the override from ``set_health`` if any, else the card's value."""
        return self._health.get(agent_id, self.card(agent_id).health)

    def set_health(self, agent_id: str, health: str) -> None:
        """Override an agent's health (e.g. from a host health probe)."""
        self.card(agent_id)
        self._health[agent_id] = health


def _items(value, id_key: str) -> list:
    """Normalise a list, a single object, or a mapping keyed by id into a list of objects/dicts."""
    if isinstance(value, list):
        return value
    if isinstance(value, Mapping):
        if id_key in value:
            return [value]
        return [{id_key: k, **v} for k, v in value.items()]
    raise ValueError(f"expected a list or mapping, got {type(value).__name__}")


def _is_seed_scores(doc: Mapping) -> bool:
    return bool(doc) and all(isinstance(v, Mapping) and v and set(v) <= set(LEVELS) for v in doc.values())


def _read_documents(path: Path) -> list[Mapping]:
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix.lower() in (".yaml", ".yml", ".json"))
        return [d for f in files for d in _read_documents(f)]
    text = path.read_text(encoding="utf-8")
    doc = json.loads(text) if path.suffix.lower() == ".json" else yaml.safe_load(text)
    if doc is None:
        return []
    if isinstance(doc, list):  # a bare list of cards
        return [{"agents": doc}]
    if not isinstance(doc, Mapping):
        raise ValueError(f"{path}: unsupported document type {type(doc).__name__}")
    if "agent_id" in doc:
        return [{"agents": [doc]}]
    if any(k in doc for k in _DOC_KEYS):
        return [doc]
    if "classes" in doc and "grantable" in doc:
        return [{"access": doc}]
    if _is_seed_scores(doc):
        return [{"seed_scores": doc}]
    raise ValueError(f"{path}: not a registry document (expected one of {', '.join(_DOC_KEYS)})")
