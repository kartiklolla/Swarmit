"""Policy agent: checks the facts against the bank's policies and reports each rule as met, breached or open.

Policies are free text ("TPRM-04. Vendors must notify ... within 72 hours of discovery, at the notice
address in their contract."), so rules are recognised by wording:
  notice      "notify ... within N hours"            (TPRM-04)  -> also emits breach_notice_compliant
  assurance   "independent assurance" / "SOC 2"      (TPRM-02)
  encryption  "encrypted end to end" / "encrypted"   (SEC-06)
  fourth      "Fourth parties ... must be assessed"  (TPRM-05)

Demo 1 gives the "breach" side of the notice conflict: the bank's incident record says the first notice
reached the Third-Party Risk Office on 2026-02-09, six days after discovery, and Cobalt's email went to a
retired mailbox. AssessmentReader says "compliant" from Cobalt's own attestation.

L1 and L2: all four rules (demo 1 must show the full picture at L1, so the rules are not split by level).
L3: L2 + LLM-read obligations.
Each finding cites the policy text (and the incident record), and links the upstream claims it relied on.
"""
from __future__ import annotations

import re

from swarm.agents.base import BaseAgent, find_dates, parse_date

RULES = {
    "notice": r"\bnotify\b.*\bwithin\s+(\d+)\s+hours\b",
    "assurance": r"independent assurance|SOC 2",
    "encryption": r"\bencrypt\w*\b.*\b(third part\w*|vendor\w*)|\b(third part\w*|vendor\w*)\b.*\bencrypt\w*",
    "fourth": r"\bfourth part\w*\b.*\bassess\w*",
}


class PolicyAgent(BaseAgent):
    agent_id = "policy"
    capability = "policy.check"
    consumes = ["contract_findings", "assessment_findings", "transfer_findings", "taxonomy_class"]
    produces = ["policy_findings"]
    tools = ["policies.get", "incidents.search"]
    levels = {"L1": {"rules": ["notice", "assurance", "encryption", "fourth"]},
              "L2": {"rules": ["notice", "assurance", "encryption", "fourth"]},
              "L3": {"rules": ["notice", "assurance", "encryption", "fourth"]}}
    description = "Checks findings against third-party risk and security policy."

    def finding(self, vendor, pol, status, why, evidence=(), derived=(), patterns=()):
        pid = pol.id
        return self.claim(vendor, f"policy:{pid}", f"{pid} {status.upper()} for {vendor}: {why}", [pol, *evidence],
                          value=status, polarity="refutes" if status == "breached" else "supports",
                          patterns=list(patterns) or [re.escape(pid)], derived_from=derived)

    def work(self) -> None:
        policies = sorted(self.records("policies.get"), key=lambda r: r.id)
        rules = {name: next((p for p in policies if re.search(pat, p.text, re.I)), None)
                 for name, pat in RULES.items() if name in self.k["rules"]}
        up = self.upstream_claims("contract_findings", "assessment_findings", "transfer_findings")
        oq = [x for x in self.inputs("assessment_findings") if "open_question" in x]
        vendors = sorted({v for v in self.vendor_ids() if not v.startswith("FP-")}
                         or {c["subject"] for c in up if c["subject"].startswith("V-")})
        logs_checked = bool(self.inputs("transfer_findings"))
        in_scope: set[tuple[str, str]] = set()   # (vendor, rule) pairs that apply
        evaluated: set[tuple[str, str]] = set()  # ... and those actually reached a status
        for vendor in vendors:
            mine = lambda pred: [c for c in up if c["subject"] == vendor and c["predicate"] == pred]  # noqa: E731

            pol = rules.get("notice")
            if pol is not None:
                in_scope.add((vendor, "notice"))
                max_h = int(re.search(RULES["notice"], pol.text, re.I).group(1))
                discovered = sorted(parse_date(c.get("value")) for c in mine("incident_discovered")
                                    if parse_date(c.get("value")))
                if not discovered and parse_date(self.spec().get("event_date")):
                    discovered = [parse_date(self.spec()["event_date"])]
                if not discovered:  # "... reported a security incident on 3 Feb"
                    discovered = find_dates(self.env.objective, not_after=self.as_of())[:1]
                for inc in sorted(self.records("incidents.search", entity_ids=[vendor], window=self.window()),
                                  key=lambda r: r.id):
                    m = re.search(r"notice received[^.]*?(\d{4}-\d{2}-\d{2})", inc.text, re.I)
                    if not (m and discovered):
                        continue
                    received, disc = parse_date(m.group(1)), discovered[0]
                    hours = (received - disc).days * 24
                    retired = bool(re.search(r"retired", inc.text, re.I))
                    ok = hours <= max_h and not retired
                    addr = mine("notice_address")
                    why = (f"notice reached the bank on {received}, {hours} h after discovery on {disc} "
                           f"(limit {max_h} h)" + ("; the vendor's email went to a retired mailbox" if retired else "")
                           + (f"; contract notice address is {addr[0]['value']}" if addr else "") + ".")
                    derived = [c["claim_id"] for c in mine("incident_discovered") + mine("breach_notice_compliant")
                               + addr]
                    self.claim(vendor, "breach_notice_compliant", f"Per {pol.id}, {why}", [pol, inc],
                               value="true" if ok else "false", polarity="supports" if ok else "refutes",
                               patterns=[r"within \d+ hours", r"notice received"], event_time=str(received),
                               derived_from=derived)
                    self.finding(vendor, pol, "met" if ok else "breached", why, [inc], derived,
                                 [r"within \d+ hours", r"notice received"])
                    evaluated.add((vendor, "notice"))
                    break

            pol = rules.get("assurance")
            if pol is not None:
                in_scope.add((vendor, "assurance"))
                for c in mine("assurance_current"):
                    ok = c.get("value") == "true"
                    self.finding(vendor, pol, "met" if ok else "breached",
                                 f"independent assurance is {'current' if ok else 'lapsed'} ({c['statement']})",
                                 derived=[c["claim_id"]], patterns=[r"assurance"])
                    evaluated.add((vendor, "assurance"))

            pol = rules.get("encryption")
            if pol is not None:
                in_scope.add((vendor, "encryption"))
                plain = mine("unencrypted_transfer")
                att = mine("attests_encryption_in_transit")
                if plain:
                    fields = sorted({c["value"] for c in plain})
                    self.finding(vendor, pol, "breached", f"transfer logs show {', '.join(fields)} sent unencrypted.",
                                 derived=[c["claim_id"] for c in plain + att], patterns=[r"encrypt"])
                    evaluated.add((vendor, "encryption"))
                elif att or mine("encryption"):
                    # Only the transfer logs can show it is met; the vendor's own word leaves it open.
                    status, why = (("met", "transfer logs show no unencrypted fields, as the contract requires.")
                                   if logs_checked else
                                   ("open_question", "the contract requires encryption and the vendor attests to "
                                    "it, but no transfer logs were checked."))
                    self.finding(vendor, pol, status, why,
                                 derived=[c["claim_id"] for c in att + mine("encryption")], patterns=[r"encrypt"])
                    evaluated.add((vendor, "encryption"))

            pol = rules.get("fourth")
            if pol is not None:
                fps = [c for c in up if c["predicate"] == "fourth_party_of" and c.get("value") == vendor]
                if fps:
                    in_scope.add((vendor, "fourth"))
                for fp in sorted({c["subject"] for c in fps}):
                    assessed = [c for c in up if c["subject"] == fp and c["predicate"] == "assurance_current"]
                    missing = [q for q in oq if q.get("subject") == fp]
                    status = "met" if assessed and not missing else "open_question"
                    self.finding(vendor, pol, status, f"fourth party {fp} " + (
                        "has a supplied assessment." if status == "met" else "has no supplied assessment."),
                        derived=[c["claim_id"] for c in fps if c["subject"] == fp], patterns=[r"[Ff]ourth parties"])
                    evaluated.add((vendor, "fourth"))

        # one item per (vendor, rule) that applies; a rule with no evidence for a vendor stays an open gap
        self.coverage = {"accounted": len(evaluated & in_scope), "in_scope": len(in_scope)}
        if self.level == "L3":
            self.llm_claims([p for p in rules.values() if p is not None],
                            "List obligations in these policies that apply to a vendor data breach.",
                            ["policy_obligation"], (vendors or ["policy"])[0])
