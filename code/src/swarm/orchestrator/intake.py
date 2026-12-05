"""Intake (PLAN §4.1, §7.3): objective text -> ObjectiveSpec + tokenized objective.

Order matters: entities are extracted from the raw text first, *then* the text is tokenized (v1 D4), so PII
never reaches the planner prompt but entity lookup still works.

Requested outputs = keyword rules ∪ the LLM's picks (closed list only, when an LLM is configured), so a partial
rule match can't silently drop something the user asked for. Entities and the time window are deterministic.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

from swarm.contracts import LLM
from swarm.orchestrator import vocab
from swarm.orchestrator.models import ObjectiveSpec

_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "eighteen": 18,
        "twenty": 20, "thirty": 30, "sixty": 60, "ninety": 90}
# month = year/12 so "12 months" and "a year" give the same window (and the same spec)
_UNIT_DAYS = {"day": 1, "week": 7, "month": 365 / 12, "quarter": 365 / 4, "year": 365}
_WINDOW_RE = re.compile(r"\b(?:last|past|previous|prior)\s+(?:(\d+|[a-z]+)\s+)?(day|week|month|quarter|year)s?\b",
                        re.I)


@dataclass
class IntakeResult:
    spec: ObjectiveSpec
    tokenized_objective: str
    outputs_source: str  # "rules" | "llm" | "default"


def extract_entities(text: str, entity_index: dict[str, str]) -> list[str]:
    """Longest alias first; a matched span can't be reused, so 'Cobalt Logistics' never also counts as 'Cobalt'."""
    taken: list[tuple[int, int]] = []
    found: set[str] = set()
    for alias in sorted(entity_index, key=lambda a: (-len(a), a)):
        # lookarounds, not \b: \b next to punctuation ("acme inc.", "(kyc)") would never match
        for m in re.finditer(rf"(?<!\w){re.escape(alias)}(?!\w)", text, re.I):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            found.add(entity_index[alias])
    return sorted(found)


def parse_window(text: str, asof: str = vocab.DEFAULT_ASOF) -> dict:
    days = vocab.DEFAULT_WINDOW_DAYS
    m = _WINDOW_RE.search(text)
    if m:
        n_raw, unit = (m.group(1) or "1").lower(), m.group(2).lower()
        n = int(n_raw) if n_raw.isdigit() else _NUM.get(n_raw)
        if n is not None and n >= 1:          # "few"/"several"/"0": keep the default instead of guessing
            days = round(n * _UNIT_DAYS[unit])
    # P4's convention (data/check.py, eval S4): the last N days *before* as_of, i.e. [as_of - N, as_of - 1]
    today = date.fromisoformat(asof)
    return {"start": (today - timedelta(days=days)).isoformat(), "end": (today - timedelta(days=1)).isoformat(),
            "days": days}


def in_domain(text: str, entity_index: dict[str, str]) -> bool:
    """Deterministic guard: a known entity, a requested-output rule, or a vendor-risk term (vocab.DOMAIN_PATTERNS)."""
    patterns = [*vocab.DOMAIN_PATTERNS, *vocab.DISCOVERY_PATTERNS,
                *(p for ps in vocab.OUTPUT_PATTERNS.values() for p in ps)]
    return bool(extract_entities(text, entity_index)) or any(p.search(text) for p in patterns)


def match_outputs(text: str) -> list[str]:
    return sorted(o for o, pats in vocab.OUTPUT_PATTERNS.items() if any(p.search(text) for p in pats))


def classify_type(text: str, entity_ids: list[str]) -> str:
    if not entity_ids or any(p.search(text) for p in vocab.DISCOVERY_PATTERNS):
        return "discovery"
    return "investigation"


def _ask_llm_for_outputs(llm: LLM, tokenized: str) -> list[str]:
    schema = {"type": "object", "required": ["requested_outputs"],
              "properties": {"requested_outputs": {"type": "array",
                                                   "items": {"type": "string", "enum": vocab.OUTPUTS}}}}
    messages = [
        {"role": "system", "content": "You classify a bank third-party-risk question into requested outputs. "
                                      "Choose only from this list:\n"
                                      + "\n".join(f"- {k}: {v}" for k, v in vocab.OUTPUT_DESCRIPTIONS.items())},
        {"role": "user", "content": tokenized},
    ]
    out = llm.complete(messages, schema)
    picked = out.get("requested_outputs", []) if isinstance(out, dict) else []
    return sorted({o for o in picked if isinstance(o, str) and o in vocab.OUTPUTS}) if isinstance(picked, list) else []


def parse_objective(text: str, entity_index: dict[str, str], *, llm: LLM | None = None,
                    tokenize: Callable[[str], str] | None = None, asof: str = vocab.DEFAULT_ASOF) -> IntakeResult:
    entity_ids = extract_entities(text, entity_index)        # before tokenizing
    tokenized = tokenize(text) if tokenize else text
    # Rules catch the phrasings we know; the LLM (closed list only) catches what rules miss. Union, then sort:
    # a partial rule match no longer silently drops a requested output.
    rules = match_outputs(text)
    extra: list[str] = []
    if llm is not None:
        try:
            extra = _ask_llm_for_outputs(llm, tokenized)
        except Exception:  # noqa: BLE001 - no key, provider error or junk output: rules alone
            extra = []
    outputs = sorted(set(rules) | set(extra))
    source = ("rules+llm" if rules and set(extra) - set(rules) else "rules" if rules else "llm")
    if not outputs:
        outputs, source = ["exposure"], "default"
    spec = ObjectiveSpec(objective_type=classify_type(text, entity_ids), entity_ids=entity_ids,
                         time_window=parse_window(text, asof), requested_outputs=outputs)
    return IntakeResult(spec=spec, tokenized_objective=tokenized, outputs_source=source)
