"""AssessmentReader: reads what the vendor says about itself. Reports vendor claims; does not verify them.

Assessment records are free text, so this agent parses sentences:
  questionnaire  "Q14: Is all client data encrypted in transit and at rest? Answer: Yes, ..."
                 or free text: "Atlas Payroll questionnaire 2025: employee data encrypted ...; no subcontractors."
  assurance      "SOC 2 Type II report ..., issued 2024-11-15, valid for 12 months from issue."
  attestation    "Cobalt notified all affected clients ... on 4 February 2026, within 24 hours of discovery."

Demo 1: it gives the "compliant" side of the notice-timing conflict (Cobalt's attestation).
L1: questionnaire answers, the vendor's notice attestation, and whether its independent assurance is still
    current as of the end of the window (AS-07-SOC2 expired 2025-11-15: TPRM-02 needs this at L1).
L2: also the vendor's public statements (notices tagged with its ID), ruling out same-name companies
    (e.g. "Cobalt Logistics").
L3: L2, plus the LLM may add attestations the patterns missed.
"""
from __future__ import annotations

import calendar
import re
from datetime import timedelta

from swarm.agents.base import DATA_TYPE_WORDS, BaseAgent, find_dates

ATTESTATIONS = [  # topic pattern -> predicate
    (r"encrypt", "attests_encryption_in_transit"),
    (r"subcontract|fourth part|sub-?processor", "attests_subcontractors"),
    (r"incident response|breach notification", "attests_incident_process"),
]
DATA_WORDS = {"name": r"\bnames?\b", **DATA_TYPE_WORDS}
INCIDENT_WORDS = r"unauthori[sz]ed|breach|incident|compromis|attack|leak|accessed"


def add_months(d, months: int):
    """Same day N months later; if that month is shorter, its last day (31 May + 1 month = 30 June)."""
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return d.replace(year=year, month=month, day=min(d.day, calendar.monthrange(year, month)[1]))


def first_word(text: str) -> str:
    """First capitalised word that is not a filler ('The', 'A'), e.g. 'Cobalt' in 'Cobalt Logistics, a ...'."""
    for w in re.findall(r"\b[A-Z][\w&-]*", text):
        if w not in ("The", "A", "An"):
            return w
    return ""


def read_assessments(agent: BaseAgent, vendor: str, records, *, check_assurance: bool, notice_hours: int) -> int:
    """Shared by AssessmentReader and FourthParty. Returns how many records it could interpret: each record
    counts once, however many claims it gave."""
    used: set[str] = set()
    as_of = agent.as_of()
    for r in sorted(records, key=lambda r: r.id):
        t = r.text
        qa = re.search(r"Q\d+:\s*(.+?\?)\s*Answer:\s*(Yes|No)\b", t, re.I)
        if qa or re.search(r"questionnaire", t, re.I):
            question = qa.group(1) if qa else t
            for pat, pred in ATTESTATIONS:
                if not re.search(pat, question, re.I):
                    continue
                if qa:  # one question, one topic, an explicit answer
                    answer = qa.group(2).lower()
                else:   # free text may cover several topics, each with its own answer ("no subcontractors")
                    answer = "no" if re.search(r"\bno\s+(?:" + pat + r")", t, re.I) else "yes"
                agent.claim(vendor, pred, f"{vendor} attests: {question.strip()} -> {answer}.", [r], value=answer,
                            polarity="supports" if answer == "yes" else "refutes", patterns=[pat], event_time=r.ts)
                used.add(r.id)
                if qa:
                    break
        if check_assurance and re.search(r"\b(SOC ?2|PCI DSS|ISO ?27001)\b", t):
            issued = find_dates(m.group(1)) if (m := re.search(r"issued (\d{4}-\d{2}-\d{2})", t)) else []
            until = find_dates(m.group(1)) if (m := re.search(r"valid (?:to|until) (\d{4}-\d{2}-\d{2})", t)) else []
            months = re.search(r"valid for (\d+) months", t)
            if until:
                expiry = until[0]
            elif issued:
                expiry = add_months(issued[0], int(months.group(1)) if months else 12)
            else:
                expiry = None  # no readable date: nothing to conclude
            if expiry and as_of:
                current = expiry >= as_of
                kind = re.search(r"SOC ?2|PCI DSS|ISO ?27001", t).group(0)
                agent.claim(vendor, "assurance_current", f"{vendor}'s {kind} assurance is valid until {expiry}: "
                            f"{'current' if current else 'LAPSED'} as of {as_of}.", [r],
                            value="true" if current else "false", polarity="supports" if current else "refutes",
                            patterns=[r"valid", r"issued"], event_time=str(expiry))
                used.add(r.id)
        notified = re.search(r"notified .*?\bon\b", t, re.I)
        within = re.search(r"within (\d+) hours of discovery", t, re.I)
        if notified and within:
            when = find_dates(t[notified.end():notified.end() + 40], not_after=as_of)
            if when:
                hours = int(within.group(1))
                ok = hours <= notice_hours
                agent.claim(vendor, "breach_notice_compliant",
                            f"{vendor} states it notified clients on {when[0]}, within {hours} h of discovery "
                            f"(limit {notice_hours} h): {'compliant' if ok else 'late'}, per the vendor.", [r],
                            value="true" if ok else "false", polarity="supports" if ok else "refutes",
                            patterns=[r"notified"], event_time=str(when[0]))
                # "within N hours" means discovery was at most N hours earlier: round UP, never in the vendor's favour
                discovered = when[0] - timedelta(days=max(1, -(-hours // 24)))
                agent.claim(vendor, "incident_discovered", f"Per {vendor}'s attestation, the incident was discovered "
                            f"on or after {discovered}.", [r], value=str(discovered), patterns=[r"discovery"],
                            event_time=str(discovered))
                used.add(r.id)
    return len(used)


class AssessmentReaderAgent(BaseAgent):
    agent_id = "assessment-reader"
    capability = "evidence.assessment.read"
    consumes = ["entity_set"]
    produces = ["assessment_findings"]
    tools = ["assessments.get", "notices.search"]
    levels = {"L1": {"check_assurance": True, "read_notices": False, "notice_hours": 72},
              "L2": {"check_assurance": True, "read_notices": True, "notice_hours": 72},
              "L3": {"check_assurance": True, "read_notices": True, "notice_hours": 72}}
    description = "Reads vendor questionnaires, assurance reports, attestations and public statements."

    def work(self) -> None:
        used = total = 0
        vendors = self.vendor_ids()
        notices = self.records("notices.search", window=self.window()) if self.k.get("read_notices") else []
        for vendor in vendors:
            res = self.call("assessments.get", vendor_id=vendor)
            total += res.total_in_scope
            used += read_assessments(self, vendor, res.records, check_assurance=self.k["check_assurance"],
                                     notice_hours=self.k["notice_hours"])
            own = [n for n in notices if vendor in n.entity_ids]
            for n in own:
                total += 1
                if not re.search(INCIDENT_WORDS, n.text, re.I):
                    continue  # a routine announcement is not an incident disclosure
                types = sorted(k for k, p in DATA_WORDS.items() if re.search(p, n.text, re.I))
                self.claim(vendor, "vendor_disclosed_incident", f"{vendor} publicly disclosed the incident on {n.ts}"
                           + (f"; data involved: {', '.join(types)}." if types else "."), [n],
                           value=",".join(types) or None, patterns=[INCIDENT_WORDS], event_time=n.ts)
                used += 1
            # Same-name noise: a notice about nobody we know whose name starts like the vendor's.
            names = {first_word(n.text) for n in own} | {first_word(self.vendor_name(vendor) or "")}
            names.discard("")
            for n in notices:
                if not set(n.entity_ids) & set(vendors) and first_word(n.text) in names:
                    total += 1
                    self.claim(n.id, "unrelated_entity", f"Notice {n.id} mentions '{first_word(n.text)}' but is "
                               f"about a different company; ruled out for {vendor}.", [n], value="true",
                               polarity="refutes", patterns=[re.escape(first_word(n.text))], event_time=n.ts)
                    used += 1
            if self.level == "L3":
                self.llm_claims(res.records, "List any further security attestations the vendor makes.",
                                [p for _, p in ATTESTATIONS], vendor)
        self.coverage = {"accounted": used, "in_scope": max(total, used)}
