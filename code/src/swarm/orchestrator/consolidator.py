"""Consolidator (PLAN §4.7): build the risk insight from a template over claims. No LLM decides anything here.

- findings: claims with citations that Challenge did not refute
- unsupported: claims with no citation, or refuted / marked unsupported by Challenge
- contradictions: validated claims that disagree (yes/no answers, opposite polarity, opposing predicates; issue #11)
- gaps: capabilities nobody could supply, plus evidence an agent reported as incomplete
- open questions: one per gap, contradiction and unsupported claim, for the human reviewer
- confidence: a stated formula, so a reviewer can recompute it
"""
from __future__ import annotations

from collections import defaultdict
from statistics import mean

import json

from swarm.contracts import LLM
from swarm.orchestrator import vocab
from swarm.orchestrator.models import ObjectiveSpec, RiskInsight

CONFIDENCE_FORMULA = "mean(r of accepted results) × 0.9^gaps × 0.95^contradictions"


def _count(v) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def truth(value) -> str | None:
    """'yes'/'True'/'y' -> 'true', 'no'/'false'/'n' -> 'false', anything else -> None (same rule as P3's agents)."""
    v = str(value).strip().lower() if value is not None else ""
    return "true" if v in ("yes", "true", "y") else "false" if v in ("no", "false", "n") else None


def answer(c: dict) -> str:
    """A yes/no claim's answer: its value if that is yes/no, else its polarity."""
    return truth(c.get("value")) or ("true" if c.get("polarity") == "supports" else "false")


def _sides(cs: list[dict]) -> list[dict]:
    return [{k: c.get(k) for k in ("claim_id", "agent_id", "capability", "polarity", "value", "statement")}
            for c in sorted(cs, key=lambda c: c["claim_id"])]


def find_contradictions(claims: list[dict]) -> list[dict]:
    """Issue #11, matching P3's Challenge agent so the report and the verdicts agree:
    - yes/no claims (value yes/no/true/false, or no value) on the same (subject, predicate) conflict when their
      answers differ, e.g. breach_notice_compliant true vs false;
    - claims with any other value are separate statements (receives_field name / dob / address), so they
      conflict only on opposite polarity for the same value;
    - vocab.OPPOSING_PREDICATES pairs different predicates that contradict each other."""
    groups: dict[tuple[str, str, str | None], list[dict]] = defaultdict(list)
    for c in claims:
        v = c.get("value")
        groups[(c["subject"], c["predicate"], None if v is None or truth(v) else str(v))].append(c)
    out = []
    for (subject, predicate, value), cs in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1], str(kv[0][2]))):
        answers = {answer(c) for c in cs} if value is None else {c["polarity"] for c in cs}
        if len(answers) > 1:
            out.append({"subject": subject, "predicate": predicate, "sides": _sides(cs)})
    for first, second in sorted(vocab.OPPOSING_PREDICATES.items()):
        for subject in sorted({c["subject"] for c in claims}):
            says = [c for c in claims if c["subject"] == subject and c["predicate"] == first and answer(c) == "true"]
            shows = [c for c in claims if c["subject"] == subject and c["predicate"] == second
                     and c["polarity"] == "supports"]
            if says and shows:
                out.append({"subject": subject, "predicate": f"{first} vs {second}", "sides": _sides(says + shows)})
    return out


def build_insight(*, investigation_id: str, objective: str, spec: ObjectiveSpec, claims: list[dict],
                  verdicts: dict[str, dict], hypotheses: list[dict], swarm: list[dict], plan_gaps: list[dict],
                  node_gaps: list[dict], outcomes: list[dict], decision_hash: str) -> RiskInsight:
    findings, unsupported = [], []
    for c in claims:
        v = verdicts.get(c["claim_id"], {})
        verdict = v.get("verdict", "unchallenged")
        entry = {"claim_id": c["claim_id"], "agent_id": c["agent_id"], "capability": c["capability"],
                 "subject": c["subject"], "predicate": c["predicate"], "polarity": c["polarity"],
                 "value": c.get("value"), "statement": c["statement"], "verdict": verdict,
                 "citations": [{"evidence_id": x["evidence_id"], "quote": x["quote"]} for x in c["citations"]]}
        if not c["citations"]:
            unsupported.append({**entry, "why": "no citation"})
        elif verdict in ("refuted", "unsupported"):
            unsupported.append({**entry, "why": f"challenge: {verdict} ({v.get('reason', '')})"})
        else:
            findings.append(entry)

    contradictions = find_contradictions([{**f} for f in findings])

    # Hypotheses are agent output too: keep one only if its supporting claims survived (template over
    # validated claims, PLAN §4.7). A hypothesis that names no supporting claims is kept but marked unlinked.
    surviving = {f["claim_id"] for f in findings}
    kept = []
    for h in hypotheses:
        if not isinstance(h, dict):
            continue
        support = h.get("supporting_claims")
        if isinstance(support, list) and support:
            backed = sorted(str(c) for c in support if c in surviving)
            if not backed:
                unsupported.append({"claim_id": f"hypothesis:{h.get('id')}", "agent_id": "risk.analyze",
                                    "capability": "risk.analyze", "statement": str(h.get("statement", "")),
                                    "verdict": "unsupported", "citations": [],
                                    "why": "none of its supporting claims survived the challenge"})
                continue
            kept.append({**h, "backed_by": backed})
        else:
            kept.append({**h, "backed_by": None})
    hypotheses = kept

    gaps = [{"kind": "plan", "type": g["type"], "needed_by": g["needed_by"], "reason": g["reason"]}
            for g in plan_gaps]
    gaps += [{"kind": "capability", **g} for g in node_gaps]
    current = [o for o in outcomes if not o.get("superseded")]   # a re-run replaced these: don't count twice
    for o in current:
        cov = o.get("coverage") if isinstance(o.get("coverage"), dict) else {}
        accounted, in_scope = _count(cov.get("accounted")), _count(cov.get("in_scope"))   # agent data: untrusted
        if o["passed"] and in_scope > accounted:
            gaps.append({"kind": "evidence", "capability": o["capability"],
                         "reason": f"covered {accounted} of {in_scope} items in scope"})

    questions = []
    for g in gaps:
        what = g.get("capability") or g.get("type")
        questions.append(f"Gap ({g['kind']}): {what}: {g['reason']}. Needs a human or a new agent.")
    for k in contradictions:
        who = " vs ".join(f"{s['agent_id']} ({s['polarity']} {s['value']})" for s in k["sides"])
        questions.append(f"Resolve conflict on {k['subject']} / {k['predicate']}: {who}.")
    for u in unsupported:
        questions.append(f"Verify claim {u['claim_id']} from {u['agent_id']}: {u['why']}.")

    rs = [o["r"] for o in current if o["passed"]]
    n_cap_gaps = sum(1 for g in gaps if g["kind"] != "evidence")
    confidence = round((mean(rs) if rs else 0.0) * 0.9 ** n_cap_gaps * 0.95 ** len(contradictions), 3)

    return RiskInsight(investigation_id=investigation_id, objective=objective, spec=spec, swarm=swarm,
                       findings=findings, hypotheses=hypotheses, contradictions=contradictions,
                       unsupported=unsupported, gaps=gaps, open_questions=questions, confidence=confidence,
                       confidence_formula=CONFIDENCE_FORMULA, decision_hash=decision_hash)


NARRATIVE_PROMPT = """You write a short summary of a third-party risk investigation for a human reviewer.
Use only the facts provided. Do not add facts, numbers or conclusions that are not in the input.
Mention contradictions and gaps plainly. At most 120 words.
Reply with JSON: {"narrative": "..."}"""


def write_narrative(llm: LLM, ins: RiskInsight) -> str | None:
    """Optional LLM summary, always labelled 'unvalidated' (PLAN §4.7). Built only from the template's own
    fields (tokenized; no run IDs or timestamps, so the LLM cache can replay it). Any failure -> None."""
    try:
        return _narrative(llm, ins)
    except Exception:  # noqa: BLE001 - odd artifacts, no key, provider down, junk output: the template stands alone
        return None


def _narrative(llm: LLM, ins: RiskInsight) -> str | None:
    facts = {"objective": ins.objective,
             "findings": [f["statement"] for f in ins.findings],
             "hypotheses": [{k: h.get(k) for k in ("id", "statement", "status")} for h in ins.hypotheses
                            if isinstance(h, dict)],
             "contradictions": [f"{k['subject']} / {k['predicate']}" for k in ins.contradictions],
             "unsupported": [u["statement"] for u in ins.unsupported],
             "gaps": [g.get("capability") or g.get("type") for g in ins.gaps],
             "confidence": ins.confidence}
    messages = [{"role": "system", "content": NARRATIVE_PROMPT},
                {"role": "user", "content": json.dumps(facts, sort_keys=True)}]
    schema = {"type": "object", "required": ["narrative"], "properties": {"narrative": {"type": "string"}}}
    out = llm.complete(messages, schema)
    text = out.get("narrative") if isinstance(out, dict) else None
    return text.strip()[:2000] if isinstance(text, str) and text.strip() else None


def _hypothesis_line(h: dict) -> str:
    """P3's RiskAnalysis shape: hypothesis_id, vendor, path, status, data_types, unencrypted, severity; plus one
    {"hypothesis_id": "overall", "severity", "most_likely"} summary row."""
    if h.get("hypothesis_id") == "overall":
        return f"- Overall severity {h.get('severity')}; most likely path: {h.get('most_likely') or 'none'}"
    data = ", ".join(h.get("data_types") or []) or "no data seen"
    plain = f"; unencrypted: {', '.join(h['unencrypted'])}" if h.get("unencrypted") else ""
    return (f"- {h.get('hypothesis_id')}: {h.get('vendor')} via {h.get('path')}, {str(h.get('status')).upper()} "
            f"(severity {h.get('severity')}; {data}{plain})")


def render_markdown(ins: RiskInsight) -> str:
    """What the human reviewer reads."""
    lines = [f"# Risk insight {ins.investigation_id}", "", f"**Objective:** {ins.objective}", "",
             f"**Confidence:** {ins.confidence} ({ins.confidence_formula})", "", "## Swarm"]
    lines += [f"- {s['capability']}: {s['agent_id']} {s['level']} ({s['origin']})" for s in ins.swarm]
    lines += ["", "## Findings"]
    for f in ins.findings:
        cites = ", ".join(c["evidence_id"] for c in f["citations"])
        lines.append(f"- {f['statement']} [{cites}] ({f['agent_id']}, challenge: {f['verdict']})")
    if ins.hypotheses:
        lines += ["", "## Hypotheses"] + [_hypothesis_line(h) for h in ins.hypotheses]
    for title, items in (("Contradictions", [f"{k['subject']} / {k['predicate']}" for k in ins.contradictions]),
                         ("Unsupported claims", [f"{u['claim_id']}: {u['why']}" for u in ins.unsupported]),
                         ("Gaps", [f"{g.get('capability') or g.get('type')}: {g['reason']}" for g in ins.gaps]),
                         ("Open questions", ins.open_questions)):
        if items:
            lines += ["", f"## {title}"] + [f"- {x}" for x in items]
    if ins.narrative:
        lines += ["", f"## Narrative ({ins.narrative_label})", ins.narrative]
    lines += ["", f"Decision hash: `{ins.decision_hash}`"]
    return "\n".join(lines)
