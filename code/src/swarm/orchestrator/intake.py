"""Intake (PLAN §4.1, §7.3): objective text -> ObjectiveSpec + tokenized objective.

Order matters: entities are extracted from the raw text first, *then* the text is tokenized (v1 D4), so PII
never reaches the planner prompt but entity lookup still works.

Deterministic rules first. The LLM is asked only when the rules cannot name a single requested output, and even
then it can only pick from the closed list.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

from swarm.contracts import LLM
from swarm.orchestrator import vocab
from swarm.orchestrator.llm import LLMUnavailable
from swarm.orchestrator.models import ObjectiveSpec

_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "six": 6, "nine": 9, "twelve": 12, "eighteen": 18,
        "a": 1, "an": 1}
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
        for m in re.finditer(rf"\b{re.escape(alias)}\b", text, re.I):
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
        n = int(n_raw) if n_raw.isdigit() else _NUM.get(n_raw, 1)
        days = round(n * _UNIT_DAYS[unit])
    end = date.fromisoformat(asof)
    return {"start": (end - timedelta(days=days)).isoformat(), "end": end.isoformat(), "days": days}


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
    out = llm.complete(messages, schema).get("requested_outputs", [])
    return sorted({o for o in out if o in vocab.OUTPUTS})


def parse_objective(text: str, entity_index: dict[str, str], *, llm: LLM | None = None,
                    tokenize: Callable[[str], str] | None = None, asof: str = vocab.DEFAULT_ASOF) -> IntakeResult:
    entity_ids = extract_entities(text, entity_index)        # before tokenizing
    tokenized = tokenize(text) if tokenize else text
    outputs, source = match_outputs(text), "rules"
    if not outputs and llm is not None:
        try:
            outputs, source = _ask_llm_for_outputs(llm, tokenized), "llm"
        except LLMUnavailable:
            outputs = []
    if not outputs:
        outputs, source = ["exposure"], "default"
    spec = ObjectiveSpec(objective_type=classify_type(text, entity_ids), entity_ids=entity_ids,
                         time_window=parse_window(text, asof), requested_outputs=outputs)
    return IntakeResult(spec=spec, tokenized_objective=tokenized, outputs_source=source)
