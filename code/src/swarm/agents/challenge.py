"""Challenge: the fact-checker. Runs after the others, on every run (maker-checker: never its own claims).

L1: conflicting claims (same subject + predicate, different answer) and claims with no citation.
L2: also looks for counter-evidence to vendor attestations itself, and cites it:
    "all data encrypted in transit" vs transfer logs with unencrypted fields, and the change record that
    explains it (e.g. AS-07-Q25 vs TR-FD-3-... and CHG-2188).
L3: L2, plus the LLM may flag further inconsistencies in the evidence it fetched.

Output `verdicts`: one per input claim: upheld | contested | refuted | unsupported.
"""
from __future__ import annotations

import re
from collections import defaultdict

from swarm.agents.base import BaseAgent, truth


class ChallengeAgent(BaseAgent):
    agent_id = "challenge"
    capability = "evidence.challenge"
    consumes = ["claims"]
    produces = ["verdicts"]
    tools = ["contracts.get", "transfers.search", "assessments.get", "notices.search", "incidents.search",
             "changes.search", "policies.get", "graph.neighbors"]
    levels = {"L1": {"check_logs": False}, "L2": {"check_logs": True}, "L3": {"check_logs": True}}
    description = "Challenges other agents' claims: contradictions, missing citations, attestations vs logs."

    def work(self) -> None:
        claims = sorted({c["claim_id"]: c for t in self.env.inputs for c in self.upstream_claims(t)}.values(),
                        key=lambda c: c["claim_id"])
        verdicts = {c["claim_id"]: {"claim_id": c["claim_id"], "verdict": "upheld", "reason": "", "evidence_ids": []}
                    for c in claims}
        for c in claims:
            if not c.get("citations"):
                verdicts[c["claim_id"]].update(verdict="unsupported", reason="no citation")

        # Yes/no claims conflict when their answers differ ('yes', 'Yes' and 'true' are the same answer; a claim
        # with no value answers by its polarity). Valued claims (exposure_path=FD-3 vs FD-1) are different
        # statements and only conflict on opposite polarity.
        def answer(c):
            t = truth(c.get("value"))
            return t if t is not None else ("true" if c.get("polarity") == "supports" else "false")

        groups = defaultdict(list)
        for c in claims:
            v = c.get("value")
            groups[(c["subject"], c["predicate"], None if v is None or truth(v) else v)].append(c)
        for (subj, pred, val), cs in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1], str(kv[0][2]))):
            answers = {answer(c) for c in cs} if val is None else {c.get("polarity") for c in cs}
            if len(answers) > 1:
                ids = [c["claim_id"] for c in cs]
                for c in cs:
                    if verdicts[c["claim_id"]]["verdict"] == "upheld":
                        verdicts[c["claim_id"]].update(
                            verdict="contested", reason=f"conflicts on {pred} for {subj} with "
                            + ", ".join(i for i in ids if i != c["claim_id"]))

        if self.k["check_logs"]:
            for c in claims:
                if c["predicate"] != "attests_encryption_in_transit" or truth(c.get("value")) != "true":
                    continue
                vendor = c["subject"]
                fields = sorted({x["value"] for x in claims if x["subject"] == vendor
                                 and x["predicate"] == "receives_field"}) or None
                logs = self.records("transfers.search", vendor_ids=[vendor], fields=fields, window=self.window())
                plain = sorted((r for r in logs if r.fields.get("unencrypted_fields")), key=lambda r: (r.ts or "", r.id))
                if not plain:
                    continue
                feeds = sorted({r.fields.get("feed_id") for r in plain})
                why = [r for r in self.records("changes.search", entity_ids=feeds)  # change history has no window
                       if re.search(r"encrypt", r.text, re.I)]
                first = plain[0]
                mine = self.claim(vendor, "attestation_contradicted",
                                  f"{vendor} attests all data is encrypted in transit, but {first.id} shows "
                                  f"{', '.join(first.fields['unencrypted_fields'])} sent unencrypted "
                                  f"({len(plain)} batches from {first.ts})"
                                  + (f"; {why[0].id} explains why." if why else "."),
                                  [first, *why[:1]], value="true", patterns=[r"unencrypted", r"encrypt"],
                                  derived_from=[c["claim_id"]], event_time=first.ts)
                verdicts[c["claim_id"]].update(verdict="refuted", reason=mine.statement,
                                               evidence_ids=[first.id] + [w.id for w in why[:1]])

        self.artifacts["verdicts"] = [verdicts[k] for k in sorted(verdicts)]
        self.coverage = {"accounted": len(claims), "in_scope": len(claims)}
        if self.level == "L3":
            self.llm_claims(list(self.served.values())[:40], "Point out evidence that contradicts a vendor "
                            "attestation.", ["attestation_contradicted"], "challenge")
