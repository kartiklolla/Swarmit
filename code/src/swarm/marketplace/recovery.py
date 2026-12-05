"""Recovery ladder (PLAN §6.3). Pure decision logic; the service applies strikes and emits events.

The orchestrator's (P2's) history shape is the primary one (issue #5, item 4): its list for one task, with
the current failed attempt **already appended**::

    {"listing": (agent_id, level), "grade": Grade | None, "violations": [Violation],
     "event": "attempt" | "crash" | "upgrade_declined" | "upgrade_approved",
     "attempt_id": str, "target": (agent_id, level)}          # target only on upgrade_* entries

``normalize_history`` converts it to the internal shape below, dropping the current attempt (the last
attempt/crash entry), so both shapes behave the same. After an ``upgrade_declined`` entry the answer is a
swap, and a declined upgrade is never offered again.

Internal history shape: the prior steps **on this node**, oldest first, **excluding** the attempt that just
failed (that one is passed as ``listing``/``grade``/``violations``). Three entry kinds:

- context: ``{"ctx": dict, "capability": str}`` (either key may be alone). The node's selection ctx (the
  same dict passed to ``select``) and capability. **Put one first in every history, including the empty
  history of a first failure**: it is how ``on_failure`` (frozen signature, no ctx argument) knows the
  minimum level, budget, domain, maker-checker and vendor rules for a swap or upgrade, and which audit
  chain (``ctx["investigation_id"]``) to write to.

- attempt: ``{"listing": [agent_id, level], "r": float | None, "outcome": str, "attempt_id": str,
  "capability": str, "investigation_id": str, "ctx": dict}`` where ``outcome`` is one of ``"passed"``,
  ``"quality"``, ``"slow"``, ``"strike"``, ``"crash"`` or ``"hang"``. Only ``listing`` is required;
  ``r`` is needed for the "did the upgrade improve?" check, ``outcome`` for the retry-once check.
  ``capability``/``investigation_id``/``ctx`` (on any entry, latest wins) tell the service which
  capability to re-rank, which audit chain to write to, and the selection ctx for a swap.
- upgrade decision: ``{"upgrade": [agent_id, level], "decision": "approved" | "declined" | "timeout"}``,
  the human's answer to an upgrade the ladder asked for. After a decline or timeout, call ``on_failure``
  again with the same failed listing/grade and this entry appended; the answer is a swap. The decision only
  applies while it is the last entry and names a higher level of the failed agent. An approved
  upgrade is followed by the upgraded attempt itself, so the entry is informational.

Example for demo 4 (TransferLog-K L1 aborted, L2 approved and aborted again)::

    node = {"ctx": {"investigation_id": "inv-4"}, "capability": "evidence.transfers.scan"}
    on_failure(("TransferLog-K", "L1"), grade_l1, [], [node])        # -> upgrade to L2 (needs human)
    on_failure(("TransferLog-K", "L2"), grade_l2, [], [
        node,
        {"listing": ["TransferLog-K", "L1"], "r": 0.0, "outcome": "slow"},
        {"upgrade": ["TransferLog-K", "L2"], "decision": "approved"},
    ])                                                               # -> swap to TransferLog-O L1
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from swarm.contracts import Grade, Listing, RecoveryAction, Violation

from .registry import level_rank
from .scoring import PASS_Q

MAX_ATTEMPTS = 4
# Plain words for the human reading a swap reason after an upgrade that did not help.
STILL = {"slow": "still too slow", "quality": "still below the quality bar",
         "quality+slow": "still too slow, with no usable result"}
DECLINED = ("declined", "timeout", "denied")
CRASHES = ("crash", "hang")


@dataclass
class RecoveryDecision:
    action: RecoveryAction
    trigger: str  # trust_strike | crash | quality | slow | quality+slow
    details: dict = field(default_factory=dict)


def as_listing(value) -> Listing:
    agent_id, level = value
    return (agent_id, level)


P2_EVENTS = ("attempt", "crash", "upgrade_declined", "upgrade_approved")


def normalize_history(history: list, listing: Listing) -> list:
    """Convert P2-shaped entries (with an ``event`` key) to the internal shape; others pass through.

    The current failed attempt is the last ``attempt``/``crash`` entry for ``listing``; P2 appends it before
    calling, so it is dropped here (it is the ``listing``/``grade`` arguments).
    """
    if not any(isinstance(h, Mapping) and "event" in h for h in history):
        return list(history)
    current = None
    for i in range(len(history) - 1, -1, -1):
        h = history[i]
        if isinstance(h, Mapping) and h.get("event") in ("attempt", "crash"):
            if as_listing(h["listing"]) == as_listing(listing):
                current = i
            break
    out = []
    for i, h in enumerate(history):
        if i == current:
            continue
        if not (isinstance(h, Mapping) and "event" in h):
            out.append(h)
            continue
        event = h["event"]
        if event not in P2_EVENTS:
            raise TypeError(f"history[{i}] has unknown event {event!r}")
        if event in ("attempt", "crash"):
            grade = h.get("grade")
            outcome = "crash" if event == "crash" else ("strike" if h.get("violations") else "attempt")
            out.append({"listing": as_listing(h["listing"]), "r": grade.r if grade is not None else None,
                        "outcome": outcome, "attempt_id": h.get("attempt_id")})
        else:
            if "target" not in h:
                raise TypeError(f"history[{i}] ({event}) has no target")
            out.append({"upgrade": as_listing(h["target"]),
                        "decision": "approved" if event == "upgrade_approved" else "declined"})
    return out


def check_history(history: list) -> None:
    """Reject entries that are not attempt, upgrade-decision or context dicts (so the cap cannot be bypassed)."""
    for i, h in enumerate(history):
        if not isinstance(h, Mapping) or not any(k in h for k in ("listing", "upgrade", "ctx", "capability")):
            raise TypeError(f"history[{i}] must be an attempt, upgrade-decision or context dict, got {h!r}")
        if "decision" in h and "upgrade" not in h:
            raise TypeError(f"history[{i}] has a decision but no upgrade listing: {h!r}")


def is_context(entry: Mapping) -> bool:
    return "listing" not in entry and "upgrade" not in entry


def attempts(history: list) -> list[dict]:
    return [h for h in history if isinstance(h, Mapping) and "listing" in h]


def history_value(history: list, key: str):
    """Latest value of ``key`` across history entries (entries may be dicts or carry it in ``ctx``)."""
    for h in reversed(history):
        if isinstance(h, Mapping):
            if key in h:
                return h[key]
            if isinstance(h.get("ctx"), Mapping) and key in h["ctx"]:
                return h["ctx"][key]
    return None


def _lower_level_attempt(prior: list[dict], listing: Listing) -> dict | None:
    """The attempt this listing was upgraded from: walking back over retries of the same listing, the most
    recent attempt by the same agent at a lower level; None if a different agent ran in between."""
    for a in reversed(prior):
        prev = as_listing(a["listing"])
        if prev == listing:
            continue  # a crash/retry of this same level
        if prev[0] == listing[0] and level_rank(prev[1]) < level_rank(listing[1]):
            return a
        return None
    return None


def failure_trigger(grade: Grade | None, violations: list[Violation]) -> str:
    """Why this attempt failed, or raise ValueError if it did not."""
    if violations:
        return "trust_strike"
    if grade is None:
        return "crash"
    parts = (["quality"] if grade.q < PASS_Q else []) + (["slow"] if grade.f < 1.0 else [])
    if not parts:
        raise ValueError("on_failure called for a passing attempt (q >= 0.7, f == 1, no violations)")
    return "+".join(parts)


def decide(listing: Listing, grade: Grade | None, violations: list[Violation], history: list, *,
           next_level: Callable[[Listing], Listing | None],
           swap: Callable[[set[str]], Listing | None],
           level_cost: Callable[[Listing], int],
           is_llm: Callable[[Listing], bool]) -> RecoveryDecision:
    """Apply PLAN §6.3 in order: attempt cap, strike, crash/hang, declined upgrade, quality/slow.

    ``next_level(listing)`` returns the agent's next eligible higher listing or None; ``swap(exclude)``
    returns the best eligible start-level listing among agents not in ``exclude``, or None.
    """
    listing = as_listing(listing)
    history = normalize_history(history, listing)
    check_history(history)
    trigger = failure_trigger(grade, violations)
    prior = attempts(history)
    tried = {as_listing(a["listing"])[0] for a in prior} | {listing[0]}
    n = len(prior) + 1

    def gap(reason: str) -> RecoveryDecision:
        return RecoveryDecision(RecoveryAction(kind="gap", target=None, needs_human=True,
                                               reason=f"capability gap: {reason}"), trigger)

    def do_swap(why: str) -> RecoveryDecision:
        target = swap(tried)
        if target is None:
            return gap(f"{why}; no other eligible agent")
        return RecoveryDecision(RecoveryAction(kind="swap", target=target, needs_human=False,
                                               reason=f"{why}; swap to next-ranked {target[0]} {target[1]}"),
                                trigger, {"excluded": sorted(tried)})

    if n >= MAX_ATTEMPTS:
        return gap(f"attempt cap of {MAX_ATTEMPTS} reached on this node")

    if trigger == "trust_strike":
        kinds = sorted({v.kind for v in violations})
        return do_swap(f"trust strike ({', '.join(kinds)}): result discarded, no upgrade offered")

    if trigger == "crash":
        if any(as_listing(a["listing"]) == listing and a.get("outcome") in CRASHES for a in prior):
            return do_swap(f"{listing[0]} {listing[1]} crashed or hung again after one retry")
        return RecoveryDecision(RecoveryAction(kind="retry", target=listing, needs_human=False,
                                               reason="crash or hang: retry once"), trigger)

    steps = [h for h in history if not is_context(h)]
    last = steps[-1] if steps else None
    if (isinstance(last, Mapping) and last.get("decision") in DECLINED and "upgrade" in last
            and as_listing(last["upgrade"])[0] == listing[0]
            and level_rank(as_listing(last["upgrade"])[1]) > level_rank(listing[1])):
        return do_swap(f"upgrade of {listing[0]} {last['decision']}")

    lower = _lower_level_attempt(prior, listing)
    if lower is not None and lower.get("r") is not None and grade.r <= lower["r"]:
        return do_swap(f"{STILL.get(trigger, trigger)} at {listing[1]}: the upgrade did not improve the grade "
                       f"({lower['r']} -> {grade.r})")

    target = next_level(listing)
    declined = {as_listing(h["upgrade"]) for h in steps if h.get("decision") in DECLINED}
    if target in declined:
        return do_swap(f"upgrade of {listing[0]} to {target[1]} was already declined")
    if target is None:
        return do_swap(f"{trigger} failure and no eligible higher level for {listing[0]}")
    checks = list(grade.reasons) or [f"Quality {grade.q:g} is below the {PASS_Q:g} pass mark."]
    details = {
        "from": list(listing), "to": list(target), "failed_checks": checks,
        "extra_cost": level_cost(target) - level_cost(listing),
        "q": grade.q, "f": grade.f, "r": grade.r,
    }
    if is_llm(target):
        details["notice"] = "sends tokenized text to the external LLM"
    return RecoveryDecision(RecoveryAction(kind="upgrade", target=target, needs_human=True,
                                           reason=f"{trigger} failure: ask a human to approve "
                                                  f"{listing[1]} -> {target[1]}"), trigger, details)
