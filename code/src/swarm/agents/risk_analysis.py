"""RiskAnalysis: competing exposure hypotheses, ranked by evidence, with a severity.

One hypothesis per data feed that reaches the vendor in the dependency graph (edge "FD-x to V-y"), plus one
per fourth party reported upstream (all levels):
  SUPPORTED    the feed is active and the transfer findings show it sending data in the window (H1: FD-3)
  REFUTED      the feed/API is decommissioned and nothing was sent in the window (H2: FD-1 / APP-API-2)
  PARTIAL      a fourth party handled some of the data (H3: PrintNest, names and addresses)
  UNCONFIRMED  active, but no transfers seen
Its own evidence (it cites only what it was served): the graph edges, change records for the feeds
(e.g. CHG-2188: dob added outside the encrypted payload; CHG-2210: legacy API decommissioned), and at L2
customer complaints that mention the exposed data (incidents.search).
Severity: high if dates of birth / ID / account data or anything unencrypted is involved; else medium.
"""
from __future__ import annotations

import re
from collections import defaultdict

from swarm.agents.base import BaseAgent

SENSITIVE = {"dob", "id_number", "account_number", "account_last4", "card_number"}
DATA_WORDS = {"dob": r"date of birth|dob", "address": r"address", "name": r"\bname"}


class RiskAnalysisAgent(BaseAgent):
    agent_id = "risk-analysis"
    capability = "risk.analyze"
    consumes = ["dependency_graph", "contract_findings", "transfer_findings", "assessment_findings"]
    produces = ["hypotheses"]
    tools = ["graph.neighbors", "changes.search", "incidents.search"]
    levels = {"L1": {"hops": 1, "fourth_parties": True, "complaints": False},
              "L2": {"hops": 2, "fourth_parties": True, "complaints": True},
              "L3": {"hops": 2, "fourth_parties": True, "complaints": True}}
    description = "Builds exposure hypotheses from the graph and evidence and rates severity."

    def work(self) -> None:
        graphs = self.inputs("dependency_graph")
        vendors = sorted({r for g in graphs for r in g.get("roots", [])}) or \
            [v for v in self.vendor_ids() if not v.startswith("FP-")]
        edges = sorted(self.records("graph.neighbors", entity_ids=vendors, hops=int(self.k.get("hops", 1))),
                       key=lambda r: r.id)
        feeds = {}  # feed -> (vendor, edge)
        for e in edges:
            f = e.fields
            if f.get("relation") == "to" and f.get("dst") in vendors:
                feeds[f["src"]] = (f["dst"], e)
        senders = defaultdict(list)  # feed -> edges into it (e.g. APP-API-2 sends FD-1)
        for e in edges:
            if e.fields.get("relation") == "sends" and e.fields.get("dst") in feeds:
                senders[e.fields["dst"]].append(e)
        integrations = [e for e in edges if e.fields.get("relation") == "integrates_with"]

        ids = sorted(set(feeds) | {e.fields["src"] for es in senders.values() for e in es})
        changes = self.records("changes.search", entity_ids=ids) if ids else []  # change history has no window
        complaints = []
        if self.k["complaints"]:
            complaints = [r for r in self.records("incidents.search", entity_ids=vendors, window=self.window())
                          if re.search(r"complain", r.text, re.I)]

        up_xfer = self.upstream_claims("transfer_findings")
        hyps = []
        for feed, (vendor, edge) in sorted(feeds.items()):
            sent = [c for c in up_xfer if c.get("feed_id") == feed and c["subject"] == vendor]
            fields = sorted({c["value"] for c in sent if c["predicate"] == "receives_field"})
            plain = sorted({c["value"] for c in sent if c["predicate"] == "unencrypted_transfer"})
            gaps = [c for c in sent if c["predicate"] == "log_gap"]
            chg = [c for c in changes if feed in c.entity_ids]
            apps = senders.get(feed, [])
            app_ids = {e.fields["src"] for e in apps}
            legacy = [e for e in integrations if e.fields["src"] in app_ids]
            decom = edge.fields.get("status") == "decommissioned"
            if fields:
                # Data moved in the window. A feed recorded as decommissioned that still sends is worse, not better.
                status = "supported"
                why = [r for r in chg if re.search(r"encrypt|added", r.text, re.I)]
                hurt = [r for r in complaints if any(re.search(DATA_WORDS[d], r.text, re.I) for d in fields
                                                    if d in DATA_WORDS)]
                evidence = [edge, *why, *hurt[:1]]
                sev = "high" if (set(fields) & SENSITIVE or plain or decom) else "medium"
                state = "is recorded as DECOMMISSIONED but still" if decom else "is active and"
                text = (f"H-{feed} SUPPORTED: {feed} to {vendor} {state} sent {', '.join(fields)} in the window"
                        + (f"; unencrypted: {', '.join(plain)}" if plain else "")
                        + (f"; {why[0].id} explains it" if why else "")
                        + (f"; customer complaint {hurt[0].id} matches the data" if hurt else "") + ".")
                polarity = "supports"
            elif decom:
                status, sev = "refuted", "none"
                gone = [r for r in chg if re.search(r"decommission|delet", r.text, re.I)]
                evidence = [edge, *gone]
                text = (f"H-{feed} REFUTED: {feed} is decommissioned and sent nothing in the window"
                        + (f"; {gone[0].id} confirms deletion" if gone else "")
                        + (f". The old 'integrates_with' edge {legacy[0].id} is stale." if legacy else "."))
                polarity = "refutes"
            else:
                status, sev = "unconfirmed", "low"
                evidence, polarity = [edge], "refutes"
                text = f"H-{feed} UNCONFIRMED: no transfers on {feed} seen in the window."
            c = self.claim(vendor, "exposure_path", text, evidence, value=feed, polarity=polarity,
                           patterns=[re.escape(feed), r"encrypt", r"decommission", r"date of birth"],
                           derived_from=[x["claim_id"] for x in sent])
            hyps.append({"hypothesis_id": f"H-{feed}", "vendor": vendor, "path": feed, "status": status,
                         "data_types": fields, "unencrypted": plain, "severity": sev,
                         "log_gaps": [g["value"] for g in gaps], "evidence_ids": [r.id for r in evidence]
                         + [r.id for r in legacy], "claim_ids": [c.claim_id]})

        if self.k["fourth_parties"]:
            up = self.upstream_claims("assessment_findings")
            for fp in sorted({c["subject"] for c in up if c["predicate"] == "fourth_party_of"
                              and c.get("value") in vendors}):
                fc = [c for c in up if c["subject"] == fp]
                via = next(c["value"] for c in fc if c["predicate"] == "fourth_party_of")
                types = sorted({t for c in fc if c["predicate"] == "handles_data_types" for t in c["value"].split(",")})
                hyps.append({"hypothesis_id": f"H-{fp}", "vendor": via, "path": fp, "status": "partial",
                             "data_types": types, "unencrypted": [], "severity": "medium" if types else "low",
                             "log_gaps": [], "evidence_ids": sorted({cit["evidence_id"] for c in fc
                                                                     for cit in c.get("citations", [])}),
                             "claim_ids": [c["claim_id"] for c in fc]})

        rank = {"high": 3, "medium": 2, "low": 1, "none": 0}
        live = [h for h in hyps if h["status"] in ("supported", "partial")]
        overall = max((h["severity"] for h in live), key=rank.get, default="low")
        # strongest supported path: most severe, then most unencrypted fields, then most data types, then id
        supported = sorted((h for h in hyps if h["status"] == "supported"),
                           key=lambda h: (-rank[h["severity"]], -len(h["unencrypted"]), -len(h["data_types"]),
                                          h["path"]))
        self.artifacts["hypotheses"] = hyps + [{"hypothesis_id": "overall", "severity": overall,
                                                "most_likely": supported[0]["path"] if supported else None}]
        self.coverage = {"accounted": len(hyps), "in_scope": len(hyps)}
        if self.level == "L3":
            self.llm_claims(changes + complaints, "Identify any further exposure paths.", ["exposure_path"],
                            (vendors or ["risk"])[0])
