"""AssessmentReader: reads what the vendor says about itself. Reports vendor claims; does not verify them.

Assessment records are free text, so this agent parses sentences:
  questionnaire  "Q14: Is all client data encrypted in transit and at rest? Answer: Yes, ..."
  assurance      "SOC 2 Type II report ..., issued 2024-11-15, valid for 12 months from issue."
  attestation    "Cobalt notified all affected clients ... on 4 February 2026, within 24 hours of discovery."

Demo 1: it gives the "compliant" side of the notice-timing conflict (Cobalt's attestation).
L1: questionnaire answers + the vendor's notice attestation.
L2: also whether its independent assurance is still current (as of the end of the window), and the vendor's
    public statements (notices.search), ruling out same-name companies (e.g. "Cobalt Logistics").
L3: L2, plus the LLM may add attestations the patterns missed.
"""
from __future__ import annotations

import re
from datetime import timedelta

from swarm.agents.base import BaseAgent, find_dates

ATTESTATIONS = [  # topic pattern -> predicate
    (r"encrypt", "attests_encryption_in_transit"),
    (r"subcontract|fourth part|sub-?processor", "attests_subcontractors"),
    (r"incident response|breach notification", "attests_incident_process"),
]
DATA_WORDS = {"name": r"\bnames?\b", "address": r"\baddress(es)?\b", "dob": r"\bdates? of birth\b|\bdob\b",
              "account_number": r"\baccount numbers?\b", "id_number": r"\bid numbers?\b"}


def add_months(d, months: int):
    y, m = divmod(d.month - 1 + months, 12)
    try:
        return d.replace(year=d.year + y, month=m + 1)
    except ValueError:
        return d.replace(year=d.year + y, month=m + 1, day=28)


def read_assessments(agent: BaseAgent, vendor: str, records, *, check_assurance: bool, notice_hours: int) -> int:
    """Shared by AssessmentReader and FourthParty. Returns how many records it could interpret."""
    used = 0
    as_of = agent.as_of()
    for r in sorted(records, key=lambda r: r.id):
        t = r.text
        qa = re.search(r"Q\d+:\s*(.+?\?)\s*Answer:\s*(Yes|No)\b", t, re.I)
        if qa or re.search(r"questionnaire", t, re.I):
            question, answer = (qa.group(1), qa.group(2).lower()) if qa else (t, "yes")
            for pat, pred in ATTESTATIONS:
                if re.search(pat, question, re.I):
                    if not qa and re.search(r"\bno\s+" + pat, t, re.I):
                        answer = "no"
                    agent.claim(vendor, pred, f"{vendor} attests: {question.strip()} -> {answer}.", [r], value=answer,
                                polarity="supports" if answer == "yes" else "refutes", patterns=[pat],
                                event_time=r.ts)
                    used += 1
        if check_assurance and re.search(r"\b(SOC ?2|PCI DSS|ISO ?27001)\b", t):
            issued = re.search(r"issued (\d{4}-\d{2}-\d{2})", t)
            until = re.search(r"valid (?:to|until) (\d{4}-\d{2}-\d{2})", t)
            months = re.search(r"valid for (\d+) months", t)
            dates = find_dates(t)
            if until:
                expiry = find_dates(until.group(1))[0]
            elif issued:
                expiry = add_months(find_dates(issued.group(1))[0], int(months.group(1)) if months else 12)
            else:
                expiry = None
            if expiry and as_of:
                current = expiry >= as_of
                kind = re.search(r"SOC ?2|PCI DSS|ISO ?27001", t).group(0)
                agent.claim(vendor, "assurance_current", f"{vendor}'s {kind} assurance is valid until {expiry}: "
                            f"{'current' if current else 'LAPSED'} as of {as_of}.", [r],
                            value="true" if current else "false", polarity="supports" if current else "refutes",
                            patterns=[r"valid", r"issued"], event_time=str(expiry))
                used += 1
            elif dates:
                used += 1
        notified = re.search(r"notified .*?\bon\b", t, re.I)
        within = re.search(r"within (\d+) hours of discovery", t, re.I)
        if notified and within:
            when = find_dates(t[notified.end():notified.end() + 40], as_of.year if as_of else None)
            if when:
                hours = int(within.group(1))
                ok = hours <= notice_hours
                agent.claim(vendor, "breach_notice_compliant",
                            f"{vendor} states it notified clients on {when[0]}, within {hours} h of discovery "
                            f"(limit {notice_hours} h): {'compliant' if ok else 'late'}, per the vendor.", [r],
                            value="true" if ok else "false", polarity="supports" if ok else "refutes",
                            patterns=[r"notified"], event_time=str(when[0]))
                discovered = when[0] - timedelta(days=max(1, hours // 24))
                agent.claim(vendor, "incident_discovered", f"Per {vendor}'s attestation, the incident was discovered "
                            f"on or after {discovered}.", [r], value=str(discovered), patterns=[r"discovery"],
                            event_time=str(discovered))
                used += 1
    return used


class AssessmentReaderAgent(BaseAgent):
    agent_id = "assessment-reader"
    capability = "evidence.assessment.read"
    consumes = ["entity_set"]
    produces = ["assessment_findings"]
    tools = ["assessments.get", "notices.search"]
    levels = {"L1": {"check_assurance": False, "read_notices": False, "notice_hours": 72},
              "L2": {"check_assurance": True, "read_notices": True, "notice_hours": 72},
              "L3": {"check_assurance": True, "read_notices": True, "notice_hours": 72}}
    description = "Reads vendor questionnaires, assurance reports, attestations and public statements."

    def work(self) -> None:
        used = total = 0
        for vendor in self.vendor_ids():
            res = self.call("assessments.get", vendor_id=vendor)
            total += res.total_in_scope
            used += read_assessments(self, vendor, res.records, check_assurance=self.k["check_assurance"],
                                     notice_hours=self.k["notice_hours"])
            name = self.vendor_name(vendor)
            if self.k.get("read_notices") and name:
                for n in self.records("notices.search", query=name.split()[0], window=self.window()):
                    total += 1
                    if vendor in n.entity_ids:
                        types = sorted(k for k, p in DATA_WORDS.items() if re.search(p, n.text, re.I))
                        self.claim(vendor, "vendor_disclosed_incident", f"{vendor} publicly disclosed the incident "
                                   f"on {n.ts}" + (f"; data involved: {', '.join(types)}." if types else "."), [n],
                                   value=",".join(types) or None, patterns=[r"unauthori[sz]ed", r"access"],
                                   event_time=n.ts)
                        used += 1
                    elif not n.entity_ids or not set(n.entity_ids) & set(self.vendor_ids()):
                        self.claim(n.id, "unrelated_entity", f"Notice {n.id} mentions '{name.split()[0]}' but is "
                                   f"about a different company; ruled out for {vendor}.", [n], value="true",
                                   polarity="refutes", patterns=[re.escape(name.split()[0])], event_time=n.ts)
                        used += 1
            if self.level == "L3":
                self.llm_claims(res.records, "List any further security attestations the vendor makes.",
                                [p for _, p in ATTESTATIONS], vendor)
        self.coverage = {"accounted": used, "in_scope": max(total, used)}
