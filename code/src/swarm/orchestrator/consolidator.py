"""Consolidator (PLAN §4.7): build the risk insight from a template over claims. No LLM decides anything here.

- findings: claims with citations that Challenge did not refute
- unsupported: claims with no citation, or refuted / marked unsupported by Challenge
- contradictions: validated claims about the same (subject, predicate) that disagree on polarity or value
- gaps: capabilities nobody could supply, plus evidence an agent reported as incomplete
- open questions: one per gap, contradiction and unsupported claim, for the human reviewer
- confidence: a stated formula, so a reviewer can recompute it
"""
from __future__ import annotations

from collections import defaultdict
from statistics import mean

from swarm.orchestrator.models import ObjectiveSpec, RiskInsight

CONFIDENCE_FORMULA = "mean(r of accepted results) × 0.9^gaps × 0.95^contradictions"


def find_contradictions(claims: list[dict]) -> list[dict]:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for c in claims:
        groups[(c["subject"], c["predicate"])].append(c)
    out = []
    for (subject, predicate), cs in sorted(groups.items()):
        if len({(c["polarity"], c.get("value")) for c in cs}) > 1:
            sides = [{k: c.get(k) for k in ("claim_id", "agent_id", "capability", "polarity", "value", "statement")}
                     for c in sorted(cs, key=lambda c: c["claim_id"])]
            out.append({"subject": subject, "predicate": predicate, "sides": sides})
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

    gaps = [{"kind": "plan", "type": g["type"], "needed_by": g["needed_by"], "reason": g["reason"]}
            for g in plan_gaps]
    gaps += [{"kind": "capability", **g} for g in node_gaps]
    for o in outcomes:
        cov = o.get("coverage") or {}
        if o["passed"] and cov.get("in_scope", 0) > cov.get("accounted", 0):
            gaps.append({"kind": "evidence", "capability": o["capability"],
                         "reason": f"covered {cov['accounted']} of {cov['in_scope']} items in scope"})

    questions = []
    for g in gaps:
        what = g.get("capability") or g.get("type")
        questions.append(f"Gap ({g['kind']}): {what}: {g['reason']}. Needs a human or a new agent.")
    for k in contradictions:
        who = " vs ".join(f"{s['agent_id']} ({s['polarity']} {s['value']})" for s in k["sides"])
        questions.append(f"Resolve conflict on {k['subject']} / {k['predicate']}: {who}.")
    for u in unsupported:
        questions.append(f"Verify claim {u['claim_id']} from {u['agent_id']}: {u['why']}.")

    rs = [o["r"] for o in outcomes if o["passed"]]
    n_cap_gaps = sum(1 for g in gaps if g["kind"] != "evidence")
    confidence = round((mean(rs) if rs else 0.0) * 0.9 ** n_cap_gaps * 0.95 ** len(contradictions), 3)

    return RiskInsight(investigation_id=investigation_id, objective=objective, spec=spec, swarm=swarm,
                       findings=findings, hypotheses=hypotheses, contradictions=contradictions,
                       unsupported=unsupported, gaps=gaps, open_questions=questions, confidence=confidence,
                       confidence_formula=CONFIDENCE_FORMULA, decision_hash=decision_hash)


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
        lines += ["", "## Hypotheses"] + [f"- {h.get('id')}: {h.get('statement')} ({h.get('status')})"
                                          for h in ins.hypotheses]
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
