"""P3's claim vocabulary: when do two claims contradict each other?

Used by Challenge (its `contested` verdicts) and meant for P2's consolidator (`find_contradictions`), so the
two always agree. Drop-in for the consolidator: same output shape as its current function.

Rules (issue: bogus contradictions in demo 1):
  yes/no predicates   claims conflict when their answers differ: 'yes', 'Yes' and 'true' are one answer;
                      a claim with no value answers by its polarity (breach_notice_compliant true vs false).
  valued predicates   are sets: receives_field = name, dob, address is three facts, not a conflict. Claims
                      conflict only on the SAME value with opposite polarity (exposure_path FD-3 supported vs
                      FD-3 refuted). Different values never conflict (FD-1 refuted, FD-3 supported).
  opposing pairs      different predicates that cannot both hold (OPPOSING): the vendor attests encryption in
                      transit (true) while the transfer logs show fields sent unencrypted.
"""
from __future__ import annotations

from collections import defaultdict

from swarm.agents.base import truth

# (predicate A, the answer of A that is contradicted, predicate B whose supported claims contradict it)
OPPOSING: list[tuple[str, str, str]] = [
    ("attests_encryption_in_transit", "true", "unencrypted_transfer"),
]

SIDE_KEYS = ("claim_id", "agent_id", "capability", "polarity", "value", "statement")


def answer(c: dict) -> str:
    """The yes/no answer of a claim: its value if that is a yes/no word, else its polarity."""
    t = truth(c.get("value"))
    return t if t is not None else ("true" if c.get("polarity") == "supports" else "false")


def conflict_groups(claims: list[dict]) -> list[tuple[str, str, list[dict]]]:
    """(subject, label, claims) for every set of claims that contradict each other, in a stable order."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for c in claims:
        v = c.get("value")
        yes_no = v is None or truth(v) is not None
        groups[(c["subject"], c["predicate"], None if yes_no else str(v))].append(c)
    out = []
    for (subject, predicate, value), cs in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1], str(kv[0][2]))):
        sides = {answer(c) for c in cs} if value is None else {c.get("polarity") for c in cs}
        if len(sides) > 1:
            out.append((subject, predicate, cs))

    for pred_a, answer_a, pred_b in OPPOSING:
        by_subject = defaultdict(lambda: ([], []))
        for c in claims:
            if c["predicate"] == pred_a and answer(c) == answer_a:
                by_subject[c["subject"]][0].append(c)
            elif c["predicate"] == pred_b and c.get("polarity") == "supports":
                by_subject[c["subject"]][1].append(c)
        for subject, (a, b) in sorted(by_subject.items()):
            if a and b:
                out.append((subject, f"{pred_a} vs {pred_b}", a + b))
    return out


def find_contradictions(claims: list[dict]) -> list[dict]:
    """Same shape as swarm.orchestrator.consolidator.find_contradictions: {subject, predicate, sides}."""
    return [{"subject": subject, "predicate": label,
             "sides": [{k: c.get(k) for k in SIDE_KEYS} for c in sorted(cs, key=lambda c: c["claim_id"])]}
            for subject, label, cs in conflict_groups(claims)]
