"""FourthParty: assesses a vendor's subcontractor (e.g. PrintNest, FP-01). Not in the swarm at the start:
it is recruited mid-run when ContractReader emits a `vendor_ref`.

L1: its own contract with the vendor (what it does with bank files) and whether any assurance was supplied.
L2: also its public statements about the incident (notices tagged with its ID).
L3: L2, plus LLM extraction over its contract.

When no assessment of the fourth party exists, that is reported as an open question (TPRM-05) in the
artifact, since a claim cannot cite evidence that does not exist.
"""
from __future__ import annotations

import re

from swarm.agents.assessment_reader import DATA_WORDS, INCIDENT_WORDS, read_assessments
from swarm.agents.base import BaseAgent, pick_quote

MAILING = re.compile(r"\b(print\w*|mail\w*|enclos\w*|statement\w*)\b", re.I)


class FourthPartyAgent(BaseAgent):
    agent_id = "fourth-party"
    capability = "third_party.fourth_party.assess"
    consumes = ["vendor_ref"]
    produces = ["assessment_findings"]
    tools = ["contracts.get", "notices.search", "assessments.get"]
    levels = {"L1": {"read_notices": False}, "L2": {"read_notices": True}, "L3": {"read_notices": True}}
    description = "Assesses fourth parties (a vendor's subcontractors) discovered during the run."

    def work(self) -> None:
        refs = sorted({r["entity_id"]: r for r in self.inputs("vendor_ref") if r.get("entity_id")}.values(),
                      key=lambda r: r["entity_id"])
        open_questions, done = [], 0
        for ref in refs:
            fp, via = ref["entity_id"], ref.get("via", "unknown")
            name = ref.get("name") or fp
            clauses = sorted(self.records("contracts.get", vendor_id=fp), key=lambda r: r.id)
            purpose = next((c for c in clauses if MAILING.search(c.text)), clauses[0] if clauses else None)
            if purpose is not None:
                handles = ["address", "name"] if MAILING.search(purpose.text) else []
                self.claim(fp, "fourth_party_of", f"{name} ({fp}) works for {via} under contract "
                           f"{purpose.fields.get('contract_id', '')}: {purpose.text.split('. ', 1)[-1]}", [purpose],
                           value=via, patterns=[MAILING.pattern], event_time=purpose.ts)
                if handles:
                    self.claim(fp, "handles_data_types", f"{name} prints and mails statements, so it handles "
                               "customer names and postal addresses.", [purpose], value=",".join(handles),
                               patterns=[MAILING.pattern])
            assessed = read_assessments(self, fp, self.records("assessments.get", vendor_id=fp),
                                        check_assurance=True, notice_hours=72)
            if not assessed:
                open_questions.append({"subject": fp, "open_question": f"No assessment of fourth party {name} ({fp}) "
                                       f"has been supplied by {via}.", "policy_hint": "fourth-party assessment"})
            if self.k.get("read_notices"):
                for n in self.records("notices.search", window=self.window()):
                    if fp in n.entity_ids:  # matched by ID, so no name is needed and no same-name mix-up
                        types = sorted(k for k, p in DATA_WORDS.items() if re.search(p, n.text, re.I))
                        quote = pick_quote(n.text, [INCIDENT_WORDS])
                        self.claim(fp, "fourth_party_statement", f"{name} stated on {n.ts}: \"{quote}\"", [n],
                                   value=",".join(types) or None, quotes={n.id: quote}, event_time=n.ts)
            if self.level == "L3":
                self.llm_claims(clauses, "State which bank data this subcontractor handles.",
                                ["handles_data_types"], fp)
            done += 1
        self.coverage = {"accounted": done, "in_scope": len(refs)}
        self.artifacts["assessment_findings"] = [c.model_dump(mode="json") for c in
                                                 sorted(self.claims, key=lambda c: c.claim_id)] + open_questions
