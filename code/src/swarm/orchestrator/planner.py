"""Planner (PLAN §4.2, §7): which capabilities does this objective need?

1. Plan cache: keyed by ObjectiveSpec + catalogue version. A hit skips the LLM entirely.
2. LLM proposal: capability IDs from a closed enum, temperature 0, sorted and de-duplicated.
3. Code validation: unknown IDs dropped; post-stages removed (added back at the end); every type the requested
   outputs need gets a producer; every exact `consumes` gets a producer (backward chaining); a type nobody
   produces becomes a **gap**, never a "closest match".
No LLM (or no key and no cached answer) -> the same validation with an empty proposal = deterministic fallback.
"""
from __future__ import annotations

import json

from swarm.contracts import LLM, Capability, canonical_json, sha256_hex
from swarm.orchestrator import vocab
from swarm.orchestrator.models import ObjectiveSpec, Plan, PlanNode

SYSTEM_PROMPT = """You are the planner of a bank's agent-swarm marketplace for third-party (vendor) risk.
Given an investigation request, choose the capabilities needed to answer it.
Rules:
- Use only capability IDs from the catalogue. Never invent IDs.
- Choose what the question needs; prerequisites are added automatically from consumes/produces.
- Do not choose evidence.challenge; it always runs at the end.
- Reply with JSON: {"capabilities": [ids], "rationale": "one short paragraph"}."""


def catalogue_version(catalogue: list[Capability]) -> str:
    return sha256_hex(canonical_json(sorted(catalogue, key=lambda c: c.id)))[:16]


def is_wildcard(t: str) -> bool:
    return "*" in t


class Planner:
    def __init__(self, llm: LLM | None, cache: dict[str, Plan] | None = None):
        self.llm = llm
        self.cache: dict[str, Plan] = {} if cache is None else cache

    def plan(self, spec: ObjectiveSpec, objective: str, catalogue: list[Capability],
             sources: list[dict] | None = None, *, cacheable: bool = True) -> Plan:
        """cacheable=False when intake fell back to a default output: two unrelated questions would otherwise
        share that default spec, and the second would silently get the first one's plan."""
        key = spec.key(catalogue_version(catalogue))
        if cacheable and key in self.cache:
            return self.cache[key].model_copy(update={"source": "cache"})
        proposal, rationale, source = self._propose(spec, objective, catalogue, sources or [])
        plan = validate(proposal, spec, catalogue, key=key, source=source, rationale=rationale)
        # Cache what the LLM decided, or the fallback when no LLM is configured at all. A fallback caused by a
        # passing outage is not cached, or the question would keep the reduced plan after the provider recovers.
        if cacheable and (source == "llm" or self.llm is None):
            self.cache[key] = plan
        return plan

    def _propose(self, spec, objective, catalogue, sources) -> tuple[list[str], str, str]:
        if self.llm is None:
            return [], "", "fallback"
        ids = sorted(c.id for c in catalogue)
        schema = {"type": "object", "required": ["capabilities"],
                  "properties": {"capabilities": {"type": "array", "items": {"type": "string", "enum": ids}},
                                 "rationale": {"type": "string"}}}
        user = {"objective": objective, "spec": spec.model_dump(),
                "catalogue": [c.model_dump() for c in sorted(catalogue, key=lambda c: c.id)],
                "evidence_sources": sources}
        messages = [{"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(user, sort_keys=True)}]
        try:
            out = self.llm.complete(messages, schema)
        except Exception:  # noqa: BLE001 - LLMUnavailable, odd provider replies, broken cache files: all fall back
            return [], "", "fallback"
        caps = out.get("capabilities", []) if isinstance(out, dict) else None
        if not isinstance(caps, list):
            return [], "", "fallback"
        return sorted({str(c) for c in caps}), str(out.get("rationale", "")), "llm"


def validate(proposal: list[str], spec: ObjectiveSpec, catalogue: list[Capability], *, key: str,
             source: str, rationale: str = "") -> Plan:
    caps = {c.id: c for c in catalogue}
    rejected = sorted({p for p in proposal if p not in caps})
    proposed = sorted({p for p in proposal if p in caps and p not in vocab.POST_STAGES})
    required = sorted({t for o in spec.requested_outputs for t in vocab.OUTPUT_TYPES.get(o, [])})

    selected: dict[str, str] = {}  # capability -> origin (insertion order = discovery order)
    gaps: list[dict] = []

    def producers(t: str) -> list[Capability]:
        return [c for c in catalogue if t in c.produces and c.id not in vocab.POST_STAGES]

    def produced(t: str) -> bool:
        return t in vocab.SEED_TYPES or any(t in caps[s].produces for s in selected)

    def choose(t: str) -> Capability | None:
        cands = producers(t)
        if not cands:
            return None
        # fewest inputs we don't already have, then fewest non-intake inputs, then ID. Deterministic, and keeps
        # runtime-only paths (FourthParty needs vendor_ref) out of the up-front plan even once vendor_ref's
        # producer is planned.
        def rank(c: Capability):
            exact = [x for x in c.consumes if not is_wildcard(x)]
            return (sum(1 for x in exact if not produced(x)), sum(1 for x in exact if x not in vocab.SEED_TYPES), c.id)
        return min(cands, key=rank)

    def ensure(cap_id: str, origin: str, stack: tuple[str, ...] = ()) -> None:
        if cap_id in selected or cap_id in stack:
            return
        selected[cap_id] = origin
        for t in caps[cap_id].consumes:
            if is_wildcard(t) or produced(t):
                continue    # wildcards are optional inputs: never expanded
            p = choose(t)
            if p is None:
                gaps.append({"type": t, "needed_by": cap_id, "reason": f"no capability produces {t}"})
            else:
                ensure(p.id, "prerequisite", stack + (cap_id,))

    for cap_id in proposed:
        ensure(cap_id, "proposed")
    for t in required:
        if produced(t):
            continue
        p = choose(t)
        if p is None:
            gaps.append({"type": t, "needed_by": "goal", "reason": f"no capability produces {t}"})
        else:
            ensure(p.id, "required")

    nodes = [PlanNode(capability=c, consumes=caps[c].consumes, produces=caps[c].produces, origin=selected[c])
             for c in sorted(selected)]
    nodes += [PlanNode(capability=c, consumes=caps[c].consumes, produces=caps[c].produces, origin="post_stage")
              for c in vocab.POST_STAGES if c in caps]
    return Plan(spec_key=key, capabilities=sorted(selected), nodes=nodes, required_types=required,
                gaps=sorted(gaps, key=lambda g: (g["type"], g["needed_by"])), source=source,
                goal_type=vocab.GOAL_TYPES.get(spec.objective_type, ""),
                rationale=rationale, rejected_ids=rejected)
