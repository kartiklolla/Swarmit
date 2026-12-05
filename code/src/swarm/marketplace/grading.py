"""Deterministic task grading (PLAN §5.1): ``q = S × G × C``, ``r = q × f``. No LLM.

``served`` is what the gateway reports for the attempt (``Gateway.served(attempt_id)``): one entry per tool or
LLM call, in P4's shape::

    {"tool": str, "args": dict, "simulated_ms": int, "total_in_scope": int,
     "snapshots": [{"evidence_id": str, "snapshot_hash": str, "text": str}],
     "attempt_id": str}                          # optional; an entry for another attempt is ignored

- A citation is valid only against a snapshot in these entries: same ``evidence_id``, same non-empty
  ``snapshot_hash``, and ``quote_matches(quote, text)``.
- Latency is the sum of ``simulated_ms``. The gateway's aborting call is included, so an aborted attempt sums
  past 2×SLA and gets f = 0; an entry with ``"aborted": true`` or ``"kind": "budget_aborted"`` also forces f = 0.
- The scope size is the sum of positive ``total_in_scope`` over calls, counting an exact repeat (same tool and
  same args) once. The agent's own ``coverage["in_scope"]`` is never used: the graded agent must not choose
  its own denominator.

The SLA is ``env.budget["sla_ms"]`` (P2 copies it from the listing's ``LevelSpec``); without it f = 1 and the
grade says timeliness was not checked.

Fabricated citations are reported two ways: as ``GradeDetail.fabrications`` (and ``Violation`` objects from
``GradeDetail.violations``), and inside ``Grade.reasons`` as ``"G: fabricated_citation[<attempt_id>]: ..."``
so that a caller holding only the ``Grade`` (the frozen Protocol) still carries them to ``on_failure``.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from pydantic import ValidationError

from swarm.contracts import AgentResult, Grade, TaskEnvelope, Violation, canonical_json, quote_matches

from .scoring import PASS_Q

# A validator returns the problems it found in a parsed result; an empty list means the schema check passes.
Validator = Callable[[TaskEnvelope, AgentResult], list[str]]

SLOW_FLOOR = 0.3
FABRICATION_CODES = ("unserved", "hash_mismatch", "quote_mismatch")
_FABRICATION_REASON = re.compile(r"^G: fabricated_citation\[(?P<attempt>[^\]]+)\]: (?P<detail>.*)$")


def timeliness(latency_ms: float, sla_ms: float | None, aborted: bool = False) -> float:
    """f: 1 at/below SLA, linear to 0.3 at 2×SLA, 0 above 2×SLA or when aborted."""
    if aborted:
        return 0.0
    if not sla_ms or latency_ms <= sla_ms:
        return 1.0
    if latency_ms > 2 * sla_ms:
        return 0.0
    return round(1.0 - (1.0 - SLOW_FLOOR) * (latency_ms - sla_ms) / sla_ms, 6)


def grade_fabrications(grade: Grade) -> list[tuple[str, str]]:
    """(attempt_id, detail) for each fabricated citation recorded in ``grade.reasons``."""
    out = []
    for reason in grade.reasons:
        m = _FABRICATION_REASON.match(reason)
        if m:
            out.append((m["attempt"], m["detail"]))
    return out


def default_validator(env: TaskEnvelope, res: AgentResult) -> list[str]:
    """Generic schema check used for every capability before any capability-specific validator."""
    problems: list[str] = []
    if res.status == "failed":
        problems.append("status is failed")
    produced = res.artifacts.get(env.output_type) or []
    if not res.claims and not produced:
        problems.append(f"no claims and no {env.output_type} artifacts")
    for c in res.claims:
        empty = [f for f in ("claim_id", "subject", "predicate", "statement") if not str(getattr(c, f)).strip()]
        if empty:
            problems.append(f"claim {c.claim_id or '?'} has empty {', '.join(empty)}")
    ids = [c.claim_id for c in res.claims]
    if len(ids) != len(set(ids)):
        problems.append("duplicate claim ids")
    for key in ("accounted", "in_scope"):
        v = res.coverage.get(key)
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
            problems.append(f"coverage.{key} must be a non-negative integer")
    return problems


def required_artifact_fields(output_type: str, fields: Iterable[str], min_items: int = 1) -> Validator:
    """Validator factory: ``artifacts[output_type]`` needs ``min_items`` items with every field non-empty."""
    fields = tuple(fields)

    def check(env: TaskEnvelope, res: AgentResult) -> list[str]:
        items = res.artifacts.get(output_type) or []
        problems = [f"{output_type}: expected at least {min_items} item(s), got {len(items)}"] \
            if len(items) < min_items else []
        for i, item in enumerate(items):
            missing = [f for f in fields if item.get(f) in (None, "", [], {})]
            if missing:
                problems.append(f"{output_type}[{i}] missing {', '.join(missing)}")
        return problems
    return check


@dataclass
class GradeDetail:
    """A Grade plus what the marketplace needs later: per-claim validity and fabrication findings."""
    grade: Grade
    claim_valid: dict[str, bool] = field(default_factory=dict)
    claim_parents: dict[str, list[str]] = field(default_factory=dict)
    fabrications: list[str] = field(default_factory=list)  # "<code>: <detail>" with codes FABRICATION_CODES
    latency_ms: float = 0
    aborted: bool = False

    def violations(self, agent_id: str, attempt_id: str) -> list[Violation]:
        """One ``fabricated_citation`` violation per invalid or unserved citation."""
        return [Violation(kind="fabricated_citation", agent_id=agent_id, attempt_id=attempt_id, detail=d)
                for d in self.fabrications]


def _calls(served: list[dict], attempt_id: str) -> list[dict]:
    """The served call entries that belong to this attempt."""
    return [e for e in served if e.get("attempt_id") in (None, attempt_id)]


def _snapshots(calls: list[dict]) -> dict[str, list[tuple[str, str]]]:
    """evidence_id -> [(snapshot hash, text)] over the calls' snapshots; snapshots without a hash are skipped."""
    out: dict[str, list[tuple[str, str]]] = {}
    for call in calls:
        for snap in call.get("snapshots") or []:
            if snap.get("evidence_id") and snap.get("snapshot_hash"):
                out.setdefault(snap["evidence_id"], []).append((snap["snapshot_hash"], snap.get("text") or ""))
    return out


def served_scope_size(calls: list[dict]) -> int | None:
    """Sum of positive ``total_in_scope`` over calls, an exact repeat (same tool and args) counted once."""
    seen: set[bytes] = set()
    total = 0
    for i, call in enumerate(calls):
        n = call.get("total_in_scope")
        if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
            continue
        key = canonical_json([call["tool"], call.get("args") or {}]) if "tool" in call else canonical_json(i)
        if key not in seen:
            seen.add(key)
            total += n
    return total or None


CoverageRule = str | list[str] | None
CoverageLookup = Callable[[str], CoverageRule]


class Grader:
    """Computes grades; capability-specific output checks are plugged in with ``register``.

    ``coverage`` gives each capability's coverage rule (``none``, ``scope_count`` or a list of item names;
    see ``registry``), as a mapping or a lookup such as ``Registry.coverage_rule``. For an item list, an
    item counts as found when some claim with valid citations has it as its ``predicate``.
    """

    def __init__(self, validators: Mapping[str, Validator | Iterable[Validator]] | None = None,
                 non_countable: Iterable[str] = (),
                 coverage: Mapping[str, CoverageRule] | CoverageLookup | None = None) -> None:
        self._validators: dict[str, list[Validator]] = {}
        self._non_countable = set(non_countable)
        self._coverage: CoverageLookup = (coverage.get if isinstance(coverage, Mapping)
                                          else coverage or (lambda _cap: None))
        for cap, v in (validators or {}).items():
            for fn in ([v] if callable(v) else list(v)):
                self.register(cap, fn)

    def register(self, capability: str, validator: Validator) -> None:
        """Add an output validator for one capability (runs after the default validator)."""
        self._validators.setdefault(capability, []).append(validator)

    def mark_non_countable(self, capability: str) -> None:
        """Coverage is always 1 for this capability."""
        self._non_countable.add(capability)

    def grade(self, env: TaskEnvelope, res: AgentResult | Mapping | None, served: list[dict], *,
              latency_ms: float | None = None, aborted: bool | None = None, sla_ms: float | None = None,
              scope_size: int | None = None) -> GradeDetail:
        """Grade one attempt. ``res`` may be a raw dict; one that does not parse gets S = 0.

        ``res=None`` means the attempt returned nothing (e.g. the gateway aborted it at 2×SLA): S = 0, and f
        still comes from the served latency, so the recovery ladder sees a slow/quality failure, not a crash.
        """
        calls = _calls(list(served or []), env.attempt_id)
        if latency_ms is None:
            latency_ms = sum(e["simulated_ms"] for e in calls if isinstance(e.get("simulated_ms"), (int, float)))
        if aborted is None:
            aborted = any(e.get("aborted") is True or e.get("kind") == "budget_aborted" for e in calls)
        if sla_ms is None:
            sla_ms = env.budget.get("sla_ms")
        if scope_size is None:
            scope_size = served_scope_size(calls)
        f = timeliness(latency_ms, sla_ms, aborted)
        reasons: list[str] = []
        if not sla_ms and not aborted:
            reasons.append("f: no sla_ms in the envelope budget; timeliness not checked")
        if aborted:
            reasons.append("f: aborted by gateway (over 2xSLA)")
        elif f < 1.0:
            reasons.append(f"f: latency {latency_ms}ms over SLA {sla_ms}ms" +
                           (" (over 2xSLA)" if f == 0 else ""))

        if res is None:
            reasons.insert(0, "S: no result returned")
            g = Grade(S=0.0, G=0.0, C=0.0, f=f, q=0.0, r=0.0, reasons=reasons)
            return GradeDetail(grade=g, latency_ms=latency_ms, aborted=aborted)
        if not isinstance(res, AgentResult):
            try:
                res = AgentResult.model_validate(res)
            except ValidationError as exc:
                reasons.insert(0, f"S: output does not parse as AgentResult ({exc.error_count()} errors)")
                g = Grade(S=0.0, G=0.0, C=0.0, f=f, q=0.0, r=0.0, reasons=reasons)
                return GradeDetail(grade=g, latency_ms=latency_ms, aborted=aborted)

        problems = default_validator(env, res)
        for v in self._validators.get(env.capability, []):
            problems.extend(v(env, res))
        S = 0.0 if problems else 1.0
        reasons[:0] = [f"S: {p}" for p in problems]

        G, claim_valid, fabrications, g_reasons = self._grounding(env, res, _snapshots(calls))
        reasons.extend(g_reasons)

        C, c_reason = self._coverage_factor(env, res, scope_size, claim_valid)
        if c_reason:
            reasons.append(c_reason)

        q = round(S * G * C, 6)
        r = round(q * f, 6)
        if q < PASS_Q and not problems and not g_reasons and not c_reason:
            reasons.append(f"q: {q} below {PASS_Q}")
        grade = Grade(S=S, G=G, C=C, f=f, q=q, r=r, reasons=reasons)
        return GradeDetail(grade=grade, claim_valid=claim_valid,
                           claim_parents={c.claim_id: list(c.derived_from) for c in res.claims},
                           fabrications=fabrications, latency_ms=latency_ms, aborted=aborted)

    @staticmethod
    def _grounding(env: TaskEnvelope, res: AgentResult, snaps: dict[str, list[tuple[str, str]]]
                   ) -> tuple[float, dict[str, bool], list[str], list[str]]:
        claim_valid: dict[str, bool] = {}
        fabrications: list[str] = []
        reasons: list[str] = []
        for claim in res.claims:
            ok = bool(claim.citations)
            if not ok:
                reasons.append(f"G: claim {claim.claim_id} has no citations")
            for cit in claim.citations:
                served_as = snaps.get(cit.evidence_id)
                if not served_as:
                    msg = f"unserved: claim {claim.claim_id} cites {cit.evidence_id}, not served to {env.attempt_id}"
                elif not cit.snapshot_hash or not any(h == cit.snapshot_hash for h, _ in served_as):
                    msg = (f"hash_mismatch: claim {claim.claim_id} cites {cit.evidence_id} with snapshot "
                           f"{cit.snapshot_hash[:12] or '(empty)'}, not the served snapshot")
                elif not any(h == cit.snapshot_hash and quote_matches(cit.quote, t) for h, t in served_as):
                    msg = f"quote_mismatch: claim {claim.claim_id} quote not found in {cit.evidence_id}"
                else:
                    continue
                ok = False
                fabrications.append(msg)
                reasons.append(f"G: fabricated_citation[{env.attempt_id}]: {msg}")
            claim_valid[claim.claim_id] = ok
        G = 1.0 if not res.claims else round(sum(claim_valid.values()) / len(res.claims), 6)
        return G, claim_valid, fabrications, reasons

    def _coverage_factor(self, env: TaskEnvelope, res: AgentResult, scope_size: int | None,
                         claim_valid: dict[str, bool]) -> tuple[float, str | None]:
        rule = self._coverage(env.capability)
        if env.capability in self._non_countable or rule == "none":
            return 1.0, None
        if isinstance(rule, list):
            grounded = {c.predicate for c in res.claims if claim_valid.get(c.claim_id)}
            missing = [i for i in rule if i not in grounded]
            C = round((len(rule) - len(missing)) / len(rule), 6)
            return C, (f"C: found {len(rule) - len(missing)} of {len(rule)} items; missing {', '.join(missing)}"
                       if missing else None)
        if scope_size is None:
            return 1.0, None  # the gateway reported nothing in scope: nothing to account for
        accounted = res.coverage.get("accounted")
        if not isinstance(accounted, int) or isinstance(accounted, bool):
            return 0.0, f"C: no accounted count for {scope_size} items in scope"
        C = round(min(max(accounted, 0), scope_size) / scope_size, 6)
        return C, (f"C: accounted for {accounted} of {scope_size} items in scope" if C < 1 else None)
