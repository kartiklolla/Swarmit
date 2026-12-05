"""Base agent: the template every agent is built from (docs/PLAN.md §3, §10, §11.2 P3).

An agent only writes `work()`. The base class gives it:
- tool calls by name, always through the gateway (`self.call`); every record served is remembered
- level handling: L1/L2 deterministic knobs, L3 = deterministic pass + validated LLM extraction
- claims with citations that quote the served text exactly (so grounding checks pass)
- a typed AgentResult; signing happens in the runner, never here (the agent never sees the key's use)

Agents never hold keys, paths or DB handles: everything goes through a ToolClient, which in production
is a JSON-RPC pipe to the host (runner.py) and in tests may be a direct call (host.InProcessAgentHost).
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import ClassVar, Iterable, Protocol

from swarm.contracts import (AgentResult, Citation, Claim, Denied, EvidenceRecord, Level, TaskEnvelope,
                             ToolResult, canonical_json, quote_matches, sha256_hex)


class ToolError(RuntimeError):
    """A tool or LLM call failed for a reason other than a gateway deny (e.g. no LLM key configured)."""


class ToolClient(Protocol):
    def call(self, tool: str, args: dict) -> ToolResult: ...
    def llm(self, messages: list[dict], schema: dict) -> dict: ...
    def request_access(self, resource: str, reason: str) -> dict: ...


# ── Small shared helpers ────────────────────────────────────────────────────

def snapshot_hash(record: EvidenceRecord) -> str:
    """sha256 of the whole record exactly as served (tokenized), as swarm.gateway.gateway.snapshot_hash does."""
    return sha256_hex(canonical_json(record))


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?;])\s+|\n+", text) if s.strip()]


def pick_quote(text: str, patterns: Iterable[str] = (), max_len: int = 240) -> str:
    """The first sentence matching any pattern (regex, case-insensitive); else the first sentence.
    Always a literal substring of `text`, so `quote_matches(quote, text)` holds."""
    parts = sentences(text) or [text.strip()]
    for p in patterns:
        for s in parts:
            if re.search(p, s, re.I):
                return s[:max_len]
    return parts[0][:max_len]


def parse_date(value) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                          "nov", "dec"])}
_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b|\b(\d{1,2})\s+([A-Z][a-z]{2,8})\.?(?:\s+(\d{4}))?\b")


def find_dates(text: str, default_year: int | None = None) -> list[date]:
    """Dates in free text, in order: ISO '2026-02-09' or '4 February 2026' / '3 Feb' (year from default_year)."""
    out = []
    for m in _DATE_RE.finditer(text):
        if m.group(1):
            d = parse_date(m.group(1))
        else:
            mon = MONTHS.get(m.group(3)[:3].lower())
            year = int(m.group(4)) if m.group(4) else default_year
            try:
                d = date(year, mon, int(m.group(2))) if mon and year else None
            except ValueError:
                d = None
        if d:
            out.append(d)
    return out


def as_window(w) -> list[str] | None:
    """Normalise a time window to the gateway's [start, end] form."""
    if not w:
        return None
    if isinstance(w, dict):
        w = [w.get("start"), w.get("end")]
    return [str(w[0]), str(w[1])] if len(w) == 2 and w[0] and w[1] else None


# ── The base class ──────────────────────────────────────────────────────────

class BaseAgent:
    # Declared by each agent; describe_agents() turns these into card fields for P4.
    agent_id: ClassVar[str] = ""
    capability: ClassVar[str] = ""
    consumes: ClassVar[list[str]] = []
    produces: ClassVar[list[str]] = []
    tools: ClassVar[list[str]] = []
    levels: ClassVar[dict[str, dict]] = {"L1": {}, "L2": {}, "L3": {}}  # level -> default knobs
    description: ClassVar[str] = ""

    def __init__(self, env: TaskEnvelope, client: ToolClient, knobs: dict | None = None):
        self.env = env
        self.level: Level = env.level
        self.client = client
        # card knobs (P4) override the code defaults for this level
        self.k: dict = {**self.levels.get(env.level, {}), **(knobs or {})}
        self.served: dict[str, EvidenceRecord] = {}
        self.artifacts: dict[str, list[dict]] = {}
        self.coverage: dict = {"accounted": 0, "in_scope": 0}
        self.status: str = "done"
        self._claims: dict[str, Claim] = {}

    # ── to implement ──
    def work(self) -> None:
        raise NotImplementedError

    # ── run ──
    def execute(self) -> AgentResult:
        try:
            self.work()
        except (Denied, ToolError):
            self.status = "failed"
        claims = sorted(self._claims.values(), key=lambda c: c.claim_id)
        artifacts = dict(self.artifacts)
        artifacts.setdefault(self.env.output_type, [c.model_dump(mode="json") for c in claims])
        return AgentResult(status=self.status, claims=claims, artifacts=artifacts, coverage=self.coverage)

    # ── tools ──
    def call(self, tool: str, **args) -> ToolResult:
        res = self.client.call(tool, {k: v for k, v in args.items() if v is not None})
        for r in res.records:
            self.served[r.id] = r
        return res

    def records(self, tool: str, **args) -> list[EvidenceRecord]:
        return self.call(tool, **args).records

    # ── task inputs ──
    def inputs(self, *types: str) -> list[dict]:
        return [item for t in types for item in self.env.inputs.get(t, [])]

    def upstream_claims(self, *types: str) -> list[dict]:
        return [c for c in self.inputs(*types) if isinstance(c, dict) and "predicate" in c]

    def spec(self) -> dict:
        specs = self.inputs("objective_spec")
        return specs[0] if specs else {}

    def entities(self) -> list[dict]:
        return [e for e in self.inputs("entity_set") if e.get("entity_id")]

    def vendor_ids(self) -> list[str]:
        """Vendors and fourth parties under investigation: typed entity_set first, else the scope's IDs."""
        ids = [e["entity_id"] for e in self.entities() if e.get("type", "vendor") in ("vendor", "fourth_party")]
        if not ids:
            ids = list(self.env.scope.get("entity_ids", [])) or list(self.spec().get("entity_ids", []))
        return sorted({i for i in ids if i})

    def vendor_name(self, vendor_id: str) -> str | None:
        for e in self.entities():
            if e.get("entity_id") == vendor_id and e.get("name"):
                return e["name"]
        return None

    def window(self) -> list[str] | None:
        w = self.env.scope.get("time_window") or self.spec().get("time_window")
        if not w and self.inputs("time_window"):
            w = self.inputs("time_window")[0]
        return as_window(w)

    def as_of(self) -> date | None:
        w = self.window()
        return parse_date(w[1]) if w else None

    def data_types(self) -> list[str]:
        return sorted(set(self.spec().get("data_types", []) or self.env.scope.get("data_types", [])))

    # ── claims ──
    def claim(self, subject: str, predicate: str, statement: str, evidence: Iterable[EvidenceRecord], *,
              value: str | None = None, polarity: str = "supports", patterns: Iterable[str] = (),
              quotes: dict[str, str] | None = None, event_time: str | None = None,
              derived_from: Iterable[str] = ()) -> Claim:
        evidence = sorted({r.id: r for r in evidence}.values(), key=lambda r: r.id)
        pats = list(patterns)
        cits = [Citation(evidence_id=r.id, snapshot_hash=snapshot_hash(r),
                         quote=(quotes or {}).get(r.id) or pick_quote(r.text, pats)) for r in evidence]
        key = canonical_json([subject, predicate, value, polarity, [r.id for r in evidence]])
        cid = f"{self.agent_id}:{sha256_hex(key)[:12]}"
        c = Claim(claim_id=cid, subject=subject, predicate=predicate, polarity=polarity, value=value,
                  event_time=event_time, statement=statement, citations=cits,
                  derived_from=sorted(set(derived_from)))
        self._claims[cid] = c
        return c

    @property
    def claims(self) -> list[Claim]:
        return list(self._claims.values())

    # ── L3: LLM extraction, validated against the served text ──
    def llm_claims(self, records: list[EvidenceRecord], instruction: str, predicates: list[str],
                   default_subject: str) -> list[Claim]:
        """Ask the LLM (via the gateway, tokenized text only) for claims over `records`.
        Every returned claim must cite a record we were served and quote it exactly, else it is dropped."""
        if not records:
            return []
        schema = {
            "type": "object",
            "properties": {"claims": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string"}, "predicate": {"type": "string", "enum": predicates},
                    "value": {"type": "string"}, "statement": {"type": "string"},
                    "evidence_id": {"type": "string"}, "quote": {"type": "string"}},
                "required": ["predicate", "statement", "evidence_id", "quote"]}}},
            "required": ["claims"],
        }
        messages = [
            {"role": "system", "content":
                f"You are the {self.agent_id} agent ({self.capability}). {instruction} "
                f"Use only these predicates: {', '.join(predicates)}. For every claim give the evidence_id "
                "and an exact quote copied from that record's text. Do not use outside knowledge."},
            {"role": "user", "content": json.dumps(
                [{"id": r.id, "text": r.text} for r in sorted(records, key=lambda r: r.id)], ensure_ascii=False)},
        ]
        out = self.client.llm(messages, schema) or {}
        by_id = {r.id: r for r in records}
        made: list[Claim] = []
        for item in out.get("claims", []):
            rec = by_id.get(item.get("evidence_id"))
            quote = item.get("quote") or ""
            if rec is None or item.get("predicate") not in predicates or not quote_matches(quote, rec.text):
                continue  # ungrounded LLM output is dropped, never passed on
            made.append(self.claim(item.get("subject") or default_subject, item["predicate"],
                                   item.get("statement") or "", [rec], value=item.get("value"),
                                   quotes={rec.id: quote}))
        return made
