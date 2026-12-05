"""Eligibility filters and deterministic ranking (PLAN §6.1, §6.2). Pure: no audit events here.

Selection context (``ctx``) shape, every key optional. The orchestrator's (P2's) names are accepted, and
the older names in brackets still work::

    {
      "investigation_id": str,          # audit chain for P1 events; default "marketplace"
      "min_level": "L1"|"L2"|"L3",      # [minimum_level] from task criticality; default "L1"
      "domain": str,                    # must be in card.domains (or "*"); default registry.domain
      "budget_left": int,               # [budget: int | {"cost": int}] cost units left; level cost must fit
      "producers": [str],               # [producer_agents] agents that made claims so far (maker-checker)
      "exclude_agents": [str],          # already tried on this node
      "llm_available": bool,            # False: L3 (kind "llm") listings are ineligible (issue #10)
      "output_type": str,               # type the node must produce; must be in card.produces
      "required_permissions": [str],    # must all be in card.permissions
      "data_clearance": str,            # extra per-task clearance on top of the registry access policy
      "vendor_counts": {vendor: int},   # agents per vendor already in this swarm
      "vendor_cap": int,                # max agents per vendor per swarm
    }

Maker-checker applies only to a capability that checks other agents' claims (one that consumes the
``claims`` type, i.e. ``evidence.challenge``): it rejects every agent in ``producers``. Other capabilities
ignore ``producers``, so a re-run of a task never excludes its own agent.

Every listing of the capability gets a ``Candidate``. A rejected candidate's ``rejected_because`` is one or
more short sentences ("Why not X?"), shown verbatim in the audit trail and the report.
"""
from __future__ import annotations

from collections.abc import Mapping

from swarm.contracts import AgentCard, Candidate, Capability, DecisionRecord, Level, Listing

from .registry import LEVELS, Registry, level_rank
from .scoring import ScoreBook

RANK_RULE = "lowest level >= {min}; rank by round(100*T*R) desc, then level cost asc, then agent_id asc"


CHECKED_TYPE = "claims"  # a capability consuming other agents' claims is a checker (maker-checker applies)


def minimum_level(ctx: Mapping) -> Level:
    level = ctx.get("min_level") or ctx.get("minimum_level") or "L1"
    level_rank(level)
    return level


def start_level(card: AgentCard, min_level: Level) -> Level | None:
    """The lowest level the agent offers at or above ``min_level``."""
    offered = [lv for lv in LEVELS if lv in card.levels and level_rank(lv) >= level_rank(min_level)]
    return offered[0] if offered else None


def _budget(ctx: Mapping) -> int | None:
    b = ctx.get("budget_left", ctx.get("budget"))
    if b is None:
        return None
    if isinstance(b, Mapping):
        return b.get("cost")
    return int(b)


def _names(values) -> str:
    return ", ".join(values)


def eligibility_reasons(registry: Registry, book: ScoreBook, cap: Capability, listing: Listing,
                        ctx: Mapping) -> list[str]:
    """All eligibility failures for one listing as short sentences, in PLAN §6.1 order. Empty = eligible."""
    agent_id, level = listing
    card = registry.card(agent_id)
    spec = card.levels[level]
    reasons: list[str] = []

    missing_in = sorted(set(cap.consumes) - set(card.consumes))
    missing_out = sorted(set(cap.produces) - set(card.produces))
    out_type = ctx.get("output_type")
    if out_type and out_type not in card.produces and out_type not in missing_out:
        missing_out.append(out_type)
    if missing_in:
        reasons.append(f"Does not accept {_names(missing_in)} as input.")
    if missing_out:
        reasons.append(f"Does not produce {_names(missing_out)}.")

    missing_perm = sorted(set(ctx.get("required_permissions") or []) - set(card.permissions))
    if missing_perm:
        reasons.append(f"Lacks permission {_names(missing_perm)}.")
    problem = registry.data_class_problem(card.data_classification_max, ctx.get("data_clearance"))
    if problem:
        reasons.append(problem)

    domain = ctx.get("domain") or registry.domain
    if domain and domain not in card.domains and "*" not in card.domains:
        reasons.append(f"Covers {_names(card.domains) or 'no domain'} only, not {domain}.")

    health = registry.health(agent_id)
    if health != "up":
        reasons.append(f"Health is {health}.")

    if book.is_quarantined(agent_id):
        reasons.append(f"Quarantined ({book.quarantine_reason(agent_id)}).")

    if spec.kind == "llm" and ctx.get("llm_available") is False:
        reasons.append("Needs an LLM, and none is configured.")

    budget = _budget(ctx)
    if budget is not None and spec.cost > budget:
        reasons.append(f"Costs {spec.cost}, more than the {budget} left in the budget.")

    producers = ctx.get("producers", ctx.get("producer_agents")) or []
    if CHECKED_TYPE in cap.consumes and agent_id in producers:
        reasons.append("Made claims this check would review (maker-checker).")

    cap_n = ctx.get("vendor_cap")
    if cap_n is not None:
        used = (ctx.get("vendor_counts") or {}).get(card.vendor, 0)
        if used >= cap_n:
            reasons.append(f"{card.vendor} already supplies {used} of the {cap_n} agents allowed per vendor.")

    if agent_id in (ctx.get("exclude_agents") or []):
        reasons.append("Already tried on this task.")
    return reasons


def rank(registry: Registry, book: ScoreBook, capability: str, ctx: Mapping) -> DecisionRecord:
    """Score every listing, filter, and choose; ``chosen=None`` is a capability gap. Deterministic."""
    cap = registry.capability(capability)
    if cap is None:
        return DecisionRecord(capability=capability, candidates=[], chosen=None,
                              rule=f"capability gap: unknown capability {capability}")
    min_level = minimum_level(ctx)
    eligible: list[tuple[int, int, str, Candidate]] = []
    rejected: list[Candidate] = []
    for listing in registry.listings(capability):
        agent_id, level = listing
        card = registry.card(agent_id)
        sc = book.score(listing, capability)
        start = start_level(card, min_level)
        reasons = eligibility_reasons(registry, book, cap, listing, ctx)
        if level != start:
            if level_rank(level) < level_rank(min_level):
                reasons.append(f"Below the minimum level {min_level}.")
            else:
                reasons.append(f"Starts at {start}; {level} needs an approved upgrade.")
        if reasons:
            rejected.append(Candidate(agent_id=agent_id, level=level, score=sc, rejected_because=" ".join(reasons)))
        else:
            eligible.append((-sc, card.levels[level].cost, agent_id,
                             Candidate(agent_id=agent_id, level=level, score=sc)))
    eligible.sort(key=lambda t: t[:3])
    candidates = [t[3] for t in eligible] + rejected
    rule = RANK_RULE.format(min=min_level)
    if not eligible:
        return DecisionRecord(capability=capability, candidates=candidates, chosen=None,
                              rule=f"capability gap: no eligible listing; {rule}")
    top = eligible[0][3]
    return DecisionRecord(capability=capability, candidates=candidates, chosen=(top.agent_id, top.level), rule=rule)
