"""ContractReader: finds the four key clauses in a vendor contract and names any subcontractor.

The four clauses (= the capability's coverage items): incident_notification, subcontracting, encryption,
audit_rights. Also reports the contract's notice address when it sees one (used by Policy).

L1: standard wording only ("notify ... within N hours", "subcontract", "encrypt", "audit").
L2: synonyms and number words ("inform", "sub-processor", "inspect", "examine", "five (5) business days").
L3: L2, then the LLM reads the clauses L2 could not place. Demo 2: PrintNest's contract is written in
    non-standard wording, so L1 finds 1 of 4, L2 2 of 4 and only L3 finds all 4.

Every subcontractor named in a matching clause (via the record's entity_ids, e.g. FP-01) is emitted as
`vendor_ref`, which makes the orchestrator recruit FourthParty.
"""
from __future__ import annotations

import re

from swarm.agents.base import BaseAgent

TOPICS = ["incident_notification", "subcontracting", "encryption", "audit_rights"]

PATTERNS = {
    "L1": {
        "incident_notification": [r"\bnotif\w*\b.*\bwithin\s+\d+\s+hours\b"],
        "subcontracting": [r"\bsubcontract\w*"],
        "encryption": [r"\bencrypt\w*"],
        "audit_rights": [r"\baudit\w*"],
    },
    "L2": {
        "incident_notification": [
            r"\b(notif\w*|inform\w*|report\w*)\b.*\b(breach\w*|incident\w*|security event\w*|compromise\w*)\b",
            r"\b(breach\w*|incident\w*|security event\w*|compromise\w*)\b.*\b(notif\w*|inform\w*|report\w*)\b"],
        "subcontracting": [r"\b(subcontract\w*|sub-contract\w*|sub-?processor\w*)\b"],
        "encryption": [r"\b(encrypt\w*|cryptograph\w*|AES|TLS)\b"],
        "audit_rights": [r"\b(audit\w*|inspect\w*|examin\w*)\b"],
    },
}
PATTERNS["L3"] = PATTERNS["L2"]
NOTICE_ADDRESS = re.compile(r"\bNotices?\b.*?([\w.+-]+@[\w-]+(?:\.[\w-]+)+)", re.I)

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10,
                "twelve": 12, "fourteen": 14, "thirty": 30}


def notice_hours(text: str, level: str) -> str | None:
    m = re.search(r"(\d+)\s*hours", text, re.I)
    if m:
        return m.group(1)
    if level == "L1":
        return None
    m = re.search(r"(\d+)\)?\s*(business\s+|calendar\s+)?days", text, re.I)
    if m:
        return str(int(m.group(1)) * 24)
    m = re.search(r"\b(" + "|".join(NUMBER_WORDS) + r")\b\)?\s*(?:business\s+|calendar\s+)?(hours|days)", text, re.I)
    if m:
        n = NUMBER_WORDS[m.group(1).lower()]
        return str(n * 24 if m.group(2).lower() == "days" else n)
    return None


SUBCONTRACT_STRICTNESS = ["permitted", "restricted", "prohibited"]


def subcontract_terms(text: str) -> str:
    if re.search(r"\b(shall not|may not|must not)\b", text, re.I):
        return "restricted" if re.search(r"\b(except|without|unless|consent|approval)\b", text, re.I) else "prohibited"
    return "permitted"


class ContractReaderAgent(BaseAgent):
    agent_id = "contract-reader"
    capability = "evidence.contract.review"
    consumes = ["entity_set"]
    produces = ["contract_findings", "vendor_ref"]
    tools = ["contracts.get"]
    levels = {"L1": {}, "L2": {}, "L3": {}}
    description = "Extracts incident-notice, subcontracting, encryption and audit clauses from contracts."

    def work(self) -> None:
        vendors = self.vendor_ids()
        refs: dict[str, dict] = {}
        found_total = 0
        pats = PATTERNS[self.level]
        for vendor in vendors:
            clauses = sorted(self.records("contracts.get", vendor_id=vendor), key=lambda r: r.id)
            found: set[str] = set()
            for topic in TOPICS:
                hits = [c for c in clauses if any(re.search(p, c.text, re.I) for p in pats[topic])]
                if topic == "incident_notification":
                    hits = [c for c in hits if self.level != "L1" or notice_hours(c.text, "L1")]
                    hits.sort(key=lambda c: notice_hours(c.text, self.level) is None)  # one that states a limit first
                if not hits:
                    continue
                found.add(topic)
                if topic != "subcontracting":
                    clause = hits[0]  # one clause per topic
                    value = self._value(topic, clause.text)
                    self.claim(vendor, topic, f"{vendor} contract {clause.fields.get('contract_id', '')} "
                               f"({clause.id}): {topic.replace('_', ' ')} = {value}.", [clause], value=value,
                               patterns=pats[topic], event_time=clause.ts)
                    continue
                # Subcontracting: clauses of one contract read together ("restricted, except the subcontractors
                # listed in Schedule 3"), so ONE finding with the strictest reading, citing every clause.
                terms = {c.id: subcontract_terms(c.text) for c in hits}
                value = max(terms.values(), key=SUBCONTRACT_STRICTNESS.index)
                self.claim(vendor, topic, f"{vendor} contract {hits[0].fields.get('contract_id', '')}: subcontracting "
                           f"= {value} (" + "; ".join(f"{i}: {t}" for i, t in terms.items()) + ").", hits,
                           value=value, patterns=pats[topic], event_time=max((c.ts or "" for c in hits)) or None)
                for clause in hits:  # every party named in a clause that allows it, to recruit FourthParty
                    if terms[clause.id] != "prohibited":  # a banned party is no subcontractor
                        self._add_refs(refs, vendor, clause, self.vendor_name(vendor))
            for clause in clauses:
                m = NOTICE_ADDRESS.search(clause.text)
                if m:
                    self.claim(vendor, "notice_address", f"{vendor}'s contract sets the notice address to {m.group(1)} "
                               f"({clause.id}).", [clause], value=m.group(1), patterns=[re.escape(m.group(1))],
                               event_time=clause.ts)
            if self.level == "L3" and len(found) < len(TOPICS):
                missing = [t for t in TOPICS if t not in found]
                for c in self.llm_claims(
                        clauses, "Find the clauses on: " + ", ".join(missing) + ". Value: notice period in hours "
                        "for incident_notification; permitted/restricted/prohibited for subcontracting; a short "
                        "summary for encryption and audit_rights.", missing, vendor):
                    found.add(c.predicate)
                    if c.predicate == "subcontracting" and c.value != "prohibited":
                        self._add_refs(refs, vendor, self.served[c.citations[0].evidence_id], self.vendor_name(vendor))
            found_total += len(found)

        self.coverage = {"accounted": found_total, "in_scope": len(TOPICS) * len(vendors)}
        self.artifacts["contract_findings"] = [c.model_dump(mode="json") for c in
                                               sorted(self.claims, key=lambda c: c.claim_id)]
        self.artifacts["vendor_ref"] = sorted(refs.values(), key=lambda r: r["entity_id"])

    def _value(self, topic: str, text: str) -> str | None:
        if topic == "incident_notification":
            return notice_hours(text, self.level)
        if topic == "subcontracting":
            return subcontract_terms(text)
        return {"encryption": "required", "audit_rights": "granted"}[topic]

    @staticmethod
    def _add_refs(refs: dict, vendor: str, clause, vendor_name: str | None) -> None:
        """Every other party tagged on the clause is a subcontractor. Its name is a company name in the text that
        is not the vendor's own; the subcontractor is named last ("... may subcontract to PrintNest Ltd").
        With several subcontractors on one clause, names cannot be paired to IDs, so none is given."""
        names = re.findall(r"\b([A-Z][\w&]*(?:\s+[A-Z][\w&]*)*\s+(?:Ltd|Limited|Inc|LLC|GmbH|plc|BV|SA))\b",
                           clause.text)
        own = (vendor_name or "").split()[:1]
        names = [n for n in dict.fromkeys(names) if not (own and n.split()[0] == own[0])]
        others = sorted(set(clause.entity_ids) - {vendor})
        for eid in others:
            refs.setdefault(eid, {"entity_id": eid, "type": "fourth_party", "via": vendor,
                                  "name": names[-1] if len(others) == 1 and names else None,
                                  "evidence_id": clause.id})
