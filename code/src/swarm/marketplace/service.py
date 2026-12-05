"""Concrete marketplace satisfying ``swarm.contracts.Marketplace`` (PLAN §5, §6).

All decisions are deterministic functions of the registry, the score book and the inputs. Every public
decision writes P1 events to the audit ledger: to ``ctx["investigation_id"]`` / the envelope's investigation
when known, else to the ``"marketplace"`` chain (quarantine and reinstatement are marketplace-wide).

Integration with the orchestrator (P2), which uses only the frozen Protocol (GitHub issue #5):

- ``select`` accepts P2's ctx keys (``min_level``, ``budget_left``, ``producers``, ``domain``,
  ``exclude_agents``, ``investigation_id``); see ``swarm.marketplace.selection``.
- ``grade`` returns a ``MarketplaceGrade``: a ``Grade`` whose ``violations`` lists fabricated citations, so
  P2's pass rule (no violations, q >= 0.7, f >= 1) sends them to ``on_failure`` as trust strikes.
- ``on_failure`` reads P2's history (``event`` entries, current attempt included); see
  ``swarm.marketplace.recovery``. Strikes and quarantine happen inside it; P2 never calls ``quarantine``.
  The selection ctx for a swap or upgrade is the one ``select`` last used for that agent and capability,
  unless the history carries a ``{"ctx": ...}`` entry.
- ``settle`` takes P2's per-attempt outcomes, once per investigation (repeating the identical call is a
  no-op).
- ``card(agent_id)`` looks up an ``AgentCard`` (pass ``cards=market.card`` to P2's dependencies).
"""
from __future__ import annotations

import threading
from collections.abc import Mapping

from swarm.contracts import (AgentCard, AgentResult, Audit, Capability, DecisionRecord, Grade, Listing, RecoveryAction,
                             TaskEnvelope, Violation, canonical_json, sha256_hex)

from .audit import P1_EVENT_TYPES, AuditLedger
from .grading import GradeDetail, Grader, MarketplaceGrade, grade_violations
from .recovery import (as_listing, attempts, check_history, decide, failure_trigger, history_value,
                       normalize_history)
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
        self._settled_investigations: dict[str, str] = {}   # investigation_id -> hash of its outcomes
        self.last_recovery_details: dict = {}        # upgrade-card details of the latest on_failure

    # ── helpers ─────────────────────────────────────────────────────────────

    def _emit(self, investigation_id: str | None, type: str, payload: dict):
        if type not in P1_EVENT_TYPES:
            raise ValueError(f"P1 may not emit {type}")
        return self.audit.emit(investigation_id or MARKETPLACE_CHAIN, type, self.actor, payload)

    def card(self, agent_id: str) -> AgentCard:
        """The agent's card (issue #5, item 7); raises KeyError for an unknown agent."""
        return self.registry.card(agent_id)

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
              scope_size: int | None = None) -> MarketplaceGrade:
        """Grade one attempt against the evidence served to it; emits ``result_graded``.

        ``served`` shape is documented in ``swarm.marketplace.grading``. Keyword overrides are for callers
        that know latency, abort or scope size from elsewhere. ``res=None`` grades an attempt that returned
        nothing (e.g. gateway-aborted). Fabricated citations are in the returned ``grade.violations`` (with
        ``agent_id=""``; ``on_failure`` attributes them) and in ``citation_violations(attempt_id, agent_id)``.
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
                card = self.registry.card(v.agent_id)
                listings = [((v.agent_id, lv), cap) for cap in card.capabilities for lv in card.levels]
                before = {f"{lst[1]}:{cap}": self.book.score(lst, cap) for lst, cap in listings}
                tc = self.book.strike(v.agent_id, v.kind)
                rec = {"kind": "trust", "agent_id": v.agent_id, "attempt_id": v.attempt_id,
                       "violation": v.kind, "detail": "; ".join(x.detail for x in group),
                       "count": len(group), "trust_before": tc.before,
                       "trust_after": tc.after, "result_discarded": True,
                       # every listing of the agent moves with its trust: {"L1:exposure.count": [92, 28]}
                       "scores": {k: [before[k], self.book.score(lst, cap)]
                                  for (lst, cap), k in zip(listings, before)}}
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

    def reset_scores(self, by: str) -> None:
        """Rehearsal reset: trust, competence and quarantine back to the qualification seeds; audited on the
        marketplace chain. The audit ledger itself is untouched."""
        if not by:
            raise ValueError("a reset needs the human in 'by'")
        with self._lock:
            self.book = ScoreBook(self.registry)
            self._select_ctx.clear()
            self._emit(None, "score_changed", {"reset": True, "by": by,
                                               "reason": "all scores reset to their qualification seeds"})

    # ── recovery ────────────────────────────────────────────────────────────

    @staticmethod
    def needs_recovery(grade: Grade | None, violations: list[Violation] = ()) -> bool:
        """True when ``on_failure`` must be called (P2's pass rule): no result, a violation (including the
        grade's own ``violations``), q below 0.7, or slow (f < 1)."""
        try:
            failure_trigger(grade, list(violations) + grade_violations(grade))
        except ValueError:
            return False
        return True

    def on_failure(self, listing: Listing, grade: Grade | None, violations: list[Violation], history: list,
                   *, capability: str | None = None, ctx: Mapping | None = None) -> RecoveryAction:
        """Decide the next step for a failed attempt (PLAN §6.3); emits ``recovery_decided``.

        ``grade=None`` means a real crash or hang (no result). ``violations`` are the gateway's (P2 may have
        merged ``grade.violations`` in already); the grade's own ``violations`` are added if missing, and any
        violation with an empty ``agent_id`` is attributed to ``listing``'s agent. Trust strikes and
        quarantine are applied here, once per (attempt, kind). ``history`` is P2's shape or the internal one
        (see ``swarm.marketplace.recovery``). The capability and selection ctx come from the keyword args,
        else the history, else the last ``select`` that chose this agent; the capability falls back to the
        agent's only one.

        All input is validated before any state changes: on a ValueError/TypeError (unknown listing or
        capability, malformed history, or an attempt that did not fail) no strike is applied.
        """
        listing = as_listing(listing)
        history = normalize_history(list(history or []), listing)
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
        merged = list(violations) + [v for v in grade_violations(grade) if (v.attempt_id, v.kind) not in given]
        violations = [v if v.agent_id else v.model_copy(update={"agent_id": listing[0]}) for v in merged]
        failure_trigger(grade, violations)  # ValueError if the attempt did not fail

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

        P2's outcome shape (issue #5, item 6), one per attempt, failed ones included::

            {"task_id", "attempt_id", "listing": [agent, level], "capability", "passed": bool, "r": float,
             "grade": dict | None, "violations": [kind, ...], "coverage": {...}, "claim_ids": [...],
             "review": "approve" | "reject" | "further" | "halted", "challenge": {claim_id: verdict},
             "blamed": bool, "superseded": bool}

        Settled r for one attempt:
        - ``superseded`` (a re-run replaced the answer): skipped, no score change;
        - ``grade`` None (crash or timeout): 0;
        - any ``violations``, or a strike ``on_failure`` applied: 0 (the result was discarded);
        - ``blamed`` (P2 found it to be the first wrong node of a rejected claim): 0;
        - otherwise S × G' × C × f, where G' counts a claim as grounded only if its citations were valid
          and Challenge did not mark it ``refuted``.

        Older internal shapes are still accepted: an attempt row may omit ``grade`` (this service's own grade
        is used) and give ``claims: [{"claim_id", "derived_from", "valid"}]`` or ``discarded``; separate
        ``{"kind": "challenge", "refuted_claims": [...]}`` and ``{"kind": "review", "rejected_claims": [...]}``
        entries make P1 compute the first wrong node itself (the root-most refuted/rejected/ungrounded
        ancestor in the ``derived_from`` chain).

        Claim references (in ``refuted_claims``, ``rejected_claims`` and ``derived_from``) are either
        ``"attempt_id:claim_id"`` or a plain ``claim_id``. Retries and swaps often re-emit the same claim ids, so
        a plain id means the latest attempt in ``outcomes`` that has it (the result that reached the blackboard).

        Each attempt's update ``R <- R + 0.3 (r - R)`` is applied exactly once. Settle once per investigation, at
        dissolution: repeating the identical call returns ``[]``; a different second call for the same
        investigation raises ValueError (a late verdict must not be silently dropped). Also raises, before
        changing anything, for a verdict naming a claim no attempt in ``outcomes`` has. Each returned record
        has ``listing``, ``capability``, ``before`` and ``after`` (scores), plus R and trust details, and is
        emitted as ``score_changed``.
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

        fingerprint = sha256_hex(canonical_json(outcomes))
        with self._lock:
            done = self._settled_investigations.get(investigation_id)
            if done is not None:
                if done == fingerprint:
                    return []
                raise ValueError(f"investigation {investigation_id} was already settled with different outcomes; "
                                 f"settle each investigation once, with all attempts and verdicts")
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
                if row["superseded"]:
                    self._settled.add(aid)
                    continue
                g: Grade | None = row["grade"]
                claims = row["claims"]
                why = []
                if g is None:
                    r = 0.0
                    why.append("no result (crash or timeout)")
                else:
                    refuted_here = {c for c in claims
                                    if f"{aid}:{c}" in refuted_k or row["challenge"].get(c) == "refuted"}
                    G = round(sum(1 for c, ok in claims.items() if ok and c not in refuted_here) / len(claims), 6) \
                        if claims else g.G
                    r = round(g.S * G * g.C * g.f, 6)
                    if G < g.G:
                        why.append("challenge refuted claims")
                if aid in blamed or row["blamed"]:
                    r = 0.0
                    why.append("first wrong node for a rejected claim")
                if row["discarded"]:
                    r = 0.0
                    why.append("result discarded by trust strike")
                listing, cap = row["listing"], row["capability"]
                score_before = self.book.score(listing, cap)
                r_before, r_after = self.book.apply_grade(listing, cap, r)
                self._settled.add(aid)
                score_after = self.book.score(listing, cap)
                rec = {"kind": "competence", "listing": list(listing), "capability": cap,
                       "before": score_before, "after": score_after, "attempt_id": aid, "agent_id": listing[0],
                       "level": listing[1], "r": r, "R_before": r_before, "R_after": r_after,
                       "trust": self.book.trust(listing[0]), "score_before": score_before,
                       "score_after": score_after, "reasons": why}
                changes.append(rec)
                self._emit(investigation_id, "score_changed", rec)
            self._settled_investigations[investigation_id] = fingerprint
            return changes

    def _settlement_row(self, o: Mapping) -> dict:
        aid = o["attempt_id"]
        known = self._graded.get(aid)
        detail: GradeDetail | None = known["detail"] if known else None
        if "grade" in o and o["grade"] is None:
            g = None                                   # P2: the attempt crashed or timed out
        elif o.get("grade") is not None:
            g = o["grade"] if isinstance(o["grade"], Grade) else Grade.model_validate(o["grade"])
        elif detail is not None:
            g = detail.grade
        else:
            raise ValueError(f"attempt {aid}: no grade given and none recorded")
        if "claims" in o:
            claims = {c["claim_id"]: bool(c.get("valid", True)) for c in o["claims"]}
            parents = {c["claim_id"]: list(c.get("derived_from") or []) for c in o["claims"]}
        elif detail is not None:
            claims, parents = dict(detail.claim_valid), dict(detail.claim_parents)
        else:
            claims, parents = {c: True for c in o.get("claim_ids") or []}, {}
        capability = o.get("capability") or (known["capability"] if known else None)
        if capability is None:
            raise ValueError(f"attempt {aid}: capability unknown")
        listing = as_listing(o["listing"])
        problem = self.registry.listing_problem(listing, capability)
        if problem:
            raise ValueError(f"attempt {aid}: {listing[0]} {listing[1]} is not a listing for {capability} "
                             f"({problem})")
        return {"attempt_id": aid, "listing": listing, "capability": capability, "grade": g,
                "claims": claims, "parents": parents, "challenge": dict(o.get("challenge") or {}),
                "blamed": bool(o.get("blamed")), "superseded": bool(o.get("superseded")),
                "discarded": bool(o.get("discarded")) or bool(o.get("violations")) or aid in self._discarded}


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
