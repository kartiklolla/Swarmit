"""Concrete marketplace satisfying ``swarm.contracts.Marketplace`` (PLAN §5, §6).

All decisions are deterministic functions of the registry, the score book and the inputs. Every public
decision writes P1 events to the audit ledger: to ``ctx["investigation_id"]`` / the envelope's investigation
when known, else to the ``"marketplace"`` chain (quarantine and reinstatement are marketplace-wide).

Calling rules for the orchestrator (P2), which uses only the frozen Protocol:

1. Call ``on_failure`` whenever ``needs_recovery(grade, gateway_violations)`` is true. That includes a grade
   whose q passes but which records a fabricated citation (``Grade.reasons`` entries starting with
   ``"G: fabricated_citation["``): ``on_failure`` turns those into trust strikes itself.
2. Start every recovery history with a context entry ``{"ctx": <the select ctx>, "capability": <cap>}``,
   also on the first failure, so swaps and upgrades keep the node's minimum level, budget, domain,
   maker-checker and vendor rules, and events land in the investigation's audit chain. If it is missing,
   the ctx of the last ``select`` that chose that agent for that capability is used, and the
   ``recovery_decided`` event says so (``ctx_source``).
"""
from __future__ import annotations

import threading
from collections.abc import Mapping

from swarm.contracts import (AgentResult, Audit, Capability, DecisionRecord, Grade, Listing, RecoveryAction,
                             TaskEnvelope, Violation, canonical_json, sha256_hex)

from .audit import P1_EVENT_TYPES, AuditLedger
from .grading import GradeDetail, Grader, grade_fabrications
from .recovery import as_listing, attempts, check_history, decide, failure_trigger, history_value
from .registry import Registry
from .scoring import STRIKE_FACTORS, ScoreBook
from .selection import eligibility_reasons, rank

MARKETPLACE_CHAIN = "marketplace"


def decision_hash(record: DecisionRecord) -> str:
    """Stable hash of a decision record, shown per run to demonstrate consistency (PLAN §7)."""
    return sha256_hex(canonical_json(record))


class MarketplaceService:
    """Registry + score book + grader + recovery ladder + audit, behind the frozen Marketplace protocol."""

    def __init__(self, registry: Registry, audit: Audit | None = None, grader: Grader | None = None,
                 actor: str = "marketplace") -> None:
        self.registry = registry
        self.audit: Audit = audit if audit is not None else AuditLedger()
        self.grader = grader if grader is not None else Grader(coverage=registry.coverage_rule)
        self.book = ScoreBook(registry)
        self.actor = actor
        self._lock = threading.RLock()
        self._graded: dict[str, dict] = {}          # attempt_id -> {"detail", "capability", "investigation_id"}
        self._struck: set[tuple[str, str, str]] = set()  # (attempt_id, kind, detail) already applied
        self._discarded: set[str] = set()           # attempt ids whose result a strike discarded
        self._settled: set[str] = set()             # attempt ids whose competence update is applied
        self._select_ctx: dict[tuple[str, str], dict] = {}  # (agent_id, capability) -> ctx that picked it
        self.last_recovery_details: dict = {}        # upgrade-card details of the latest on_failure

    # ── helpers ─────────────────────────────────────────────────────────────

    def _emit(self, investigation_id: str | None, type: str, payload: dict):
        if type not in P1_EVENT_TYPES:
            raise ValueError(f"P1 may not emit {type}")
        return self.audit.emit(investigation_id or MARKETPLACE_CHAIN, type, self.actor, payload)

    def capabilities(self) -> list[Capability]:
        """The capability catalogue, sorted by id."""
        return self.registry.capabilities()

    def trust(self, agent_id: str) -> float:
        return self.book.trust(agent_id)

    def competence(self, listing: Listing, capability: str) -> float:
        return self.book.competence(as_listing(listing), capability)

    def score(self, listing: Listing, capability: str) -> int:
        """``round(100 × T × R)`` for one listing on one capability."""
        return self.book.score(as_listing(listing), capability)

    def is_quarantined(self, agent_id: str) -> bool:
        return self.book.is_quarantined(agent_id)

    def scoreboard(self) -> list[dict]:
        """Every listing per capability with T, R, score, the R label and quarantine state (for the UI)."""
        rows = []
        for cap in self.registry.capabilities():
            for listing in self.registry.listings(cap.id):
                agent_id, level = listing
                rows.append({
                    "capability": cap.id, "agent_id": agent_id, "level": level,
                    "trust": self.book.trust(agent_id), "competence": self.book.competence(listing, cap.id),
                    "competence_label": self.book.label(listing, cap.id),
                    "score": self.book.score(listing, cap.id),
                    "cost": self.registry.level_spec(listing).cost,
                    "health": self.registry.health(agent_id),
                    "quarantined": self.book.is_quarantined(agent_id),
                })
        return rows

    # ── selection ───────────────────────────────────────────────────────────

    def rank(self, capability: str, ctx: Mapping | None = None) -> DecisionRecord:
        """Like ``select`` but with no audit events (for previews and "why not X?")."""
        with self._lock:
            return rank(self.registry, self.book, capability, ctx or {})

    def select(self, capability: str, ctx: dict) -> DecisionRecord:
        """Choose a listing for ``capability``; ``chosen=None`` is a capability gap.

        ``ctx`` shape is documented in ``swarm.marketplace.selection``. Emits ``candidates_considered``, one
        ``candidate_rejected`` per rejected listing and, unless there is a gap, ``agent_selected``.
        """
        ctx = ctx or {}
        with self._lock:
            record = rank(self.registry, self.book, capability, ctx)
            inv = ctx.get("investigation_id")
            self._emit(inv, "candidates_considered", {
                "capability": capability, "rule": record.rule,
                "candidates": [c.model_dump() for c in record.candidates],
            })
            for c in record.candidates:
                if c.rejected_because:
                    self._emit(inv, "candidate_rejected", {"capability": capability, "agent_id": c.agent_id,
                                                           "level": c.level, "score": c.score,
                                                           "reason": c.rejected_because})
            if record.chosen is not None:
                chosen = record.chosen
                self._select_ctx[(chosen[0], capability)] = dict(ctx)
                self._emit(inv, "agent_selected", {
                    "capability": capability, "agent_id": chosen[0], "level": chosen[1],
                    "score": self.book.score(chosen, capability),
                    "competence_label": self.book.label(chosen, capability),
                    "rule": record.rule, "decision_hash": decision_hash(record),
                })
            return record

    # ── grading ─────────────────────────────────────────────────────────────

    def grade(self, env: TaskEnvelope, res: AgentResult | None, served: list[dict], *,
              latency_ms: float | None = None, aborted: bool | None = None,
              scope_size: int | None = None) -> Grade:
        """Grade one attempt against the evidence served to it; emits ``result_graded``.

        ``served`` shape is documented in ``swarm.marketplace.grading``. Keyword overrides are for callers
        that know latency, abort or scope size from elsewhere. ``res=None`` grades an attempt that returned
        nothing (e.g. gateway-aborted). Fabricated citations found here are available from
        ``citation_violations(attempt_id, agent_id)``.
        """
        detail = self.grader.grade(env, res, served, latency_ms=latency_ms, aborted=aborted,
                                   scope_size=scope_size)
        with self._lock:
            self._graded[env.attempt_id] = {"detail": detail, "capability": env.capability,
                                            "investigation_id": env.investigation_id}
            self._emit(env.investigation_id, "result_graded", {
                "attempt_id": env.attempt_id, "task_id": env.task_id, "capability": env.capability,
                "level": env.level, "grade": detail.grade.model_dump(), "latency_ms": detail.latency_ms,
                "aborted": detail.aborted, "fabricated_citations": len(detail.fabrications),
            })
        return detail.grade

    def grade_detail(self, attempt_id: str) -> GradeDetail | None:
        with self._lock:
            g = self._graded.get(attempt_id)
            return g["detail"] if g else None

    def citation_violations(self, attempt_id: str, agent_id: str) -> list[Violation]:
        """``fabricated_citation`` violations from grading ``attempt_id`` (pass them to ``on_failure``)."""
        detail = self.grade_detail(attempt_id)
        return detail.violations(agent_id, attempt_id) if detail else []

    # ── trust, quarantine ───────────────────────────────────────────────────

    def record_violations(self, violations: list[Violation], investigation_id: str | None = None) -> list[dict]:
        """Apply trust strikes once per (attempt_id, kind); returns the trust-change records.

        Several violations of one kind in one attempt (e.g. three fabricated citations) are one strike; their
        details are kept in the record. Every strike discards the attempt's result (its settled r is 0).
        Emits ``score_changed`` per strike and ``agent_quarantined`` when trust drops below 0.5.
        """
        changes = []
        with self._lock:
            grouped: dict[tuple[str, str], list[Violation]] = {}
            for v in violations:
                if v.kind in STRIKE_FACTORS:
                    grouped.setdefault((v.attempt_id, v.kind), []).append(v)
            for key, group in grouped.items():
                if key in self._struck:
                    continue
                self._struck.add(key)
                v = group[0]
                self._discarded.add(v.attempt_id)
                tc = self.book.strike(v.agent_id, v.kind)
                rec = {"kind": "trust", "agent_id": v.agent_id, "attempt_id": v.attempt_id,
                       "violation": v.kind, "detail": "; ".join(x.detail for x in group),
                       "count": len(group), "trust_before": tc.before,
                       "trust_after": tc.after, "result_discarded": True}
                changes.append(rec)
                self._emit(investigation_id, "score_changed", rec)
                if tc.newly_quarantined:
                    self._emit(investigation_id, "agent_quarantined", {
                        "agent_id": v.agent_id, "reason": self.book.quarantine_reason(v.agent_id),
                        "trust": tc.after})
        return changes

    def quarantine(self, agent_id: str, reason: str, *, investigation_id: str | None = None) -> None:
        """Exclude an agent from selection until ``reinstate``; emits ``agent_quarantined``."""
        self.registry.card(agent_id)
        with self._lock:
            if self.book.quarantine(agent_id, reason):
                self._emit(investigation_id, "agent_quarantined", {"agent_id": agent_id, "reason": reason,
                                                                   "trust": self.book.trust(agent_id)})

    def reinstate(self, agent_id: str, by: str, note: str = "", *, trust: float | None = None,
                  investigation_id: str | None = None) -> bool:
        """A human lifts quarantine (probation); optionally reset trust. Emits ``agent_reinstated``.

        Trust is kept unless ``trust`` is given, so a reinstated agent on probation is quarantined again by
        its next strike. Returns False if the agent was not quarantined.
        """
        if not by:
            raise ValueError("reinstatement needs the human approver in 'by'")
        self.registry.card(agent_id)
        with self._lock:
            before = self.book.trust(agent_id)
            if not self.book.reinstate(agent_id, trust):
                return False
            self._emit(investigation_id, "agent_reinstated", {"agent_id": agent_id, "by": by, "note": note,
                                                              "trust_before": before,
                                                              "trust": self.book.trust(agent_id)})
            return True

    # ── recovery ────────────────────────────────────────────────────────────

    @staticmethod
    def needs_recovery(grade: Grade | None, violations: list[Violation] = ()) -> bool:
        """True when ``on_failure`` must be called: no result, a violation, a fabricated citation recorded in
        the grade, q below 0.7, or slow (f < 1)."""
        try:
            failure_trigger(grade, list(violations) + _fabrication_violations(grade, "?"))
        except ValueError:
            return False
        return True

    def on_failure(self, listing: Listing, grade: Grade | None, violations: list[Violation], history: list,
                   *, capability: str | None = None, ctx: Mapping | None = None) -> RecoveryAction:
        """Decide the next step for a failed attempt (PLAN §6.3); emits ``recovery_decided``.

        ``grade=None`` means a real crash or hang (no result). ``violations`` are the gateway's; fabricated
        citations recorded in ``grade`` are added as ``fabricated_citation`` violations of ``listing``'s
        agent. Trust strikes are applied here, once per (attempt, kind). ``history`` is the shape documented in
        ``swarm.marketplace.recovery`` (a context entry, then prior steps on this node, excluding this
        attempt). The capability and selection ctx come from the keyword args, else the history, else the
        last ``select`` that chose this agent; the capability falls back to the agent's only one.

        All input is validated before any state changes: on a ValueError/TypeError (unknown listing or
        capability, malformed history, or an attempt that did not fail) no strike is applied.
        """
        listing = as_listing(listing)
        history = list(history or [])
        check_history(history)
        self.registry.level_spec(listing)  # KeyError for an unknown agent or level
        capability = capability or history_value(history, "capability")
        if capability is None:
            caps = self.registry.card(listing[0]).capabilities
            if len(caps) != 1:
                raise ValueError(f"{listing[0]} has several capabilities; pass capability or put it in history")
            capability = caps[0]
        cap = self.registry.capability(capability)
        if cap is None:
            raise ValueError(f"unknown capability {capability}")
        if ctx is not None:
            ctx_source = "argument"
        elif history_value(history, "ctx") is not None:
            ctx, ctx_source = history_value(history, "ctx"), "history"
        elif (listing[0], capability) in self._select_ctx:
            ctx, ctx_source = self._select_ctx[(listing[0], capability)], "last_select"
        else:
            ctx, ctx_source = {}, "none"
        ctx = dict(ctx)
        inv = ctx.get("investigation_id") or history_value(history, "investigation_id")
        given = {(v.attempt_id, v.kind) for v in violations}
        all_violations = list(violations) + [v for v in _fabrication_violations(grade, listing[0])
                                             if (v.attempt_id, v.kind) not in given]
        failure_trigger(grade, all_violations)  # ValueError if the attempt did not fail
        violations = all_violations

        with self._lock:
            self.record_violations(violations, inv)

            def next_level(cur: Listing) -> Listing | None:
                nxt = self.registry.next_level(cur)
                if nxt is None or eligibility_reasons(self.registry, self.book, cap, nxt, ctx):
                    return None
                return nxt

            def swap(exclude: set[str]) -> Listing | None:
                excluded = sorted(set(ctx.get("exclude_agents") or []) | exclude)
                return rank(self.registry, self.book, capability, {**ctx, "exclude_agents": excluded}).chosen

            decision = decide(listing, grade, violations, history, next_level=next_level, swap=swap,
                              level_cost=lambda lst: self.registry.level_spec(lst).cost,
                              is_llm=lambda lst: self.registry.level_spec(lst).kind == "llm")
            a = decision.action
            if a.target is not None:
                self._select_ctx[(a.target[0], capability)] = ctx
            self._emit(inv, "recovery_decided", {
                "capability": capability, "listing": list(listing), "trigger": decision.trigger,
                "ctx_source": ctx_source,
                "action": a.kind, "target": list(a.target) if a.target else None, "needs_human": a.needs_human,
                "reason": a.reason, "attempt": len(attempts(history)) + 1, "details": decision.details,
                "violations": [v.model_dump() for v in violations],
            })
            self.last_recovery_details = decision.details
            return a

    # ── settlement ──────────────────────────────────────────────────────────

    def settle(self, investigation_id: str, outcomes: list) -> list[dict]:
        """Apply deferred competence updates at dissolution; returns score-change records.

        ``outcomes`` is a list of dicts of three kinds (``kind`` may be omitted and is then inferred):

        - ``{"kind": "attempt", "attempt_id": str, "listing": [agent_id, level], "capability": str,
          "grade": Grade | dict (optional if this service graded the attempt),
          "claims": [{"claim_id": str, "derived_from": [claim_id], "valid": bool}] (optional, likewise),
          "discarded": bool (optional)}`` — one per graded attempt.
        - ``{"kind": "challenge", "refuted_claims": [claim_id]}`` — Challenge verdicts.
        - ``{"kind": "review", "rejected_claims": [claim_id]}`` — the reviewer's rejections.

        Settled r: 0 if the result was discarded by a trust strike; otherwise S × G' × C × f where G' counts a
        claim as grounded only if its citations were valid and Challenge did not refute it. For each rejected
        claim, the first wrong node of its ``derived_from`` chain (the root-most refuted/rejected/ungrounded
        ancestor, else the claim itself) gets r = 0.

        Claim references (in ``refuted_claims``, ``rejected_claims`` and ``derived_from``) are either
        ``"attempt_id:claim_id"`` or a plain ``claim_id``. Retries and swaps often re-emit the same claim ids, so
        a plain id means the latest attempt in ``outcomes`` that has it (the result that reached the blackboard).

        Each attempt's update ``R <- R + 0.3 (r - R)`` is applied exactly once, even across repeated ``settle``
        calls (an already-settled attempt is skipped). Settle once per investigation, at dissolution, with every
        attempt and verdict. Raises ValueError, before changing anything, for a verdict naming a claim that no
        attempt in ``outcomes`` has, or one that would change an attempt already settled. Emits
        ``score_changed`` per update.
        """
        attempt_rows, refuted, rejected = [], set(), set()
        for o in outcomes:
            kind = o.get("kind") or ("attempt" if "attempt_id" in o else
                                     "challenge" if "refuted_claims" in o else
                                     "review" if "rejected_claims" in o else None)
            if kind == "attempt":
                attempt_rows.append(o)
            elif kind == "challenge":
                refuted.update(o.get("refuted_claims") or [])
            elif kind == "review":
                rejected.update(o.get("rejected_claims") or [])
            else:
                raise ValueError(f"unrecognised settlement outcome {o!r}")

        with self._lock:
            rows = [self._settlement_row(o) for o in attempt_rows]
            # claims are keyed "attempt_id:claim_id"; a plain id resolves to the latest attempt that has it
            owner = {f"{row['attempt_id']}:{cid}": row["attempt_id"] for row in rows for cid in row["claims"]}
            latest = {cid: f"{row['attempt_id']}:{cid}" for row in rows for cid in row["claims"]}

            def resolve(ref: str) -> str:
                return ref if ref in owner else latest.get(ref, ref)

            unknown = sorted(ref for ref in refuted | rejected if resolve(ref) not in owner)
            if unknown:
                raise ValueError(f"verdicts name claims no attempt in outcomes has: {', '.join(unknown)}")
            refuted_k = {resolve(c) for c in refuted}
            rejected_k = {resolve(c) for c in rejected}
            parents = {f"{row['attempt_id']}:{cid}": [resolve(x) for x in ps]
                       for row in rows for cid, ps in row["parents"].items()}
            invalid = {f"{row['attempt_id']}:{cid}" for row in rows for cid, ok in row["claims"].items() if not ok}
            wrong = refuted_k | rejected_k | invalid
            blamed: dict[str, list[str]] = {}
            for key in sorted(rejected_k):
                culprit = first_wrong_node(key, parents, wrong)
                if culprit in owner:
                    blamed.setdefault(owner[culprit], []).append(key)
            late = sorted({owner[k] for k in refuted_k} | set(blamed)) if refuted_k or blamed else []
            late = [aid for aid in late if aid in self._settled]
            if late:
                raise ValueError(f"verdicts arrived for already-settled attempts {', '.join(late)}; "
                                 f"settle each investigation once, with all attempts and verdicts")

            changes = []
            for row in rows:
                aid = row["attempt_id"]
                if aid in self._settled:
                    continue
                g: Grade = row["grade"]
                claims = row["claims"]
                if claims:
                    G = round(sum(1 for c, ok in claims.items() if ok and f"{aid}:{c}" not in refuted_k)
                              / len(claims), 6)
                else:
                    G = g.G
                r = round(g.S * G * g.C * g.f, 6)
                why = []
                if G < g.G:
                    why.append("challenge refuted claims")
                if aid in blamed:
                    r = 0.0
                    why.append(f"first wrong node for rejected claim(s) {', '.join(blamed[aid])}")
                if row["discarded"]:
                    r = 0.0
                    why.append("result discarded by trust strike")
                listing, cap = row["listing"], row["capability"]
                score_before = self.book.score(listing, cap)
                r_before, r_after = self.book.apply_grade(listing, cap, r)
                self._settled.add(aid)
                rec = {"kind": "competence", "attempt_id": aid, "agent_id": listing[0], "level": listing[1],
                       "capability": cap, "r": r, "R_before": r_before, "R_after": r_after,
                       "trust": self.book.trust(listing[0]), "score_before": score_before,
                       "score_after": self.book.score(listing, cap), "reasons": why}
                changes.append(rec)
                self._emit(investigation_id, "score_changed", rec)
            return changes

    def _settlement_row(self, o: Mapping) -> dict:
        aid = o["attempt_id"]
        known = self._graded.get(aid)
        detail: GradeDetail | None = known["detail"] if known else None
        g = o.get("grade")
        if g is None:
            if detail is None:
                raise ValueError(f"attempt {aid}: no grade given and none recorded")
            g = detail.grade
        elif not isinstance(g, Grade):
            g = Grade.model_validate(g)
        if "claims" in o:
            claims = {c["claim_id"]: bool(c.get("valid", True)) for c in o["claims"]}
            parents = {c["claim_id"]: list(c.get("derived_from") or []) for c in o["claims"]}
        elif detail is not None:
            claims, parents = dict(detail.claim_valid), dict(detail.claim_parents)
        else:
            claims, parents = {}, {}
        capability = o.get("capability") or (known["capability"] if known else None)
        if capability is None:
            raise ValueError(f"attempt {aid}: capability unknown")
        listing = as_listing(o["listing"])
        problem = self.registry.listing_problem(listing, capability)
        if problem:
            raise ValueError(f"attempt {aid}: {listing[0]} {listing[1]} is not a listing for {capability} "
                             f"({problem})")
        return {"attempt_id": aid, "listing": listing, "capability": capability, "grade": g,
                "claims": claims, "parents": parents,
                "discarded": bool(o.get("discarded")) or aid in self._discarded}


def _fabrication_violations(grade: Grade | None, agent_id: str) -> list[Violation]:
    """``fabricated_citation`` violations recorded in a grade's reasons, attributed to ``agent_id``."""
    if grade is None:
        return []
    return [Violation(kind="fabricated_citation", agent_id=agent_id, attempt_id=aid, detail=detail)
            for aid, detail in grade_fabrications(grade)]


def first_wrong_node(claim_id: str, parents: Mapping[str, list[str]], wrong: set[str]) -> str:
    """Root-most wrong claim among ``claim_id`` and its ``derived_from`` ancestors (lexical tie-break).

    A wrong ancestor counts only if none of its own ancestors is wrong; if no ancestor is wrong the
    rejected claim itself is the first wrong node.
    """
    def ancestors(cid: str) -> set[str]:
        seen: set[str] = set()
        stack = list(parents.get(cid, []))
        while stack:
            p = stack.pop()
            if p not in seen:
                seen.add(p)
                stack.extend(parents.get(p, []))
        return seen

    roots = sorted(a for a in ancestors(claim_id) if a in wrong and not (ancestors(a) & wrong))
    return roots[0] if roots else claim_id
