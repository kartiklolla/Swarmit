"""Two competing third-party transfer-log agents. Same job, different strategy (demo 4).

TransferLog-K (Kestrel): asks for the vendors' whole window with no field filter, then filters locally.
  The gateway charges simulated latency per record scanned, and an unfiltered query scans every record in
  the window, so a 12-month window is slow. Its L2 adds a verification re-scan: slower still.
TransferLog-O (Orbis): passes the data fields it needs, which the gateway serves from an index. Fast.

Transfer rows: fields {feed_id, vendor_id, fields: [...], unencrypted_fields: [...], record_count, protocol}.
Both report which fields each vendor receives, per feed, and every field sent unencrypted (with the first
date it happened). L2 also reports gaps in a feed's logs, judged against that feed's normal cadence.
"""
from __future__ import annotations

import statistics
from collections import defaultdict

from swarm.agents.base import BaseAgent, parse_date


class _TransferLogAgent(BaseAgent):
    capability = "evidence.transfers.scan"
    consumes = ["entity_set", "time_window"]
    produces = ["transfer_findings"]
    tools = ["transfers.search"]
    targeted = False

    def fetch(self):
        vendors, fields, window = self.vendor_ids(), self.data_types(), self.window()
        if self.targeted:
            res = self.call("transfers.search", vendor_ids=vendors, fields=fields or None, window=window)
            return res.records, res.total_in_scope, len(res.records)
        res = self.call("transfers.search", vendor_ids=vendors, window=window)
        if self.k.get("verify_rescan"):
            res = self.call("transfers.search", vendor_ids=vendors, window=window)  # double-entry check
        keep = [r for r in res.records if not fields or set(fields) & set(r.fields.get("fields", []))]
        return keep, res.total_in_scope, len(res.records)  # every scanned row is accounted for (kept or ruled out)

    def work(self) -> None:
        records, in_scope, examined = self.fetch()
        records = sorted(records, key=lambda r: (r.ts or "", r.id))
        wanted = set(self.data_types())
        by_field: dict[tuple, list] = defaultdict(list)
        plain: dict[tuple, list] = defaultdict(list)
        by_feed: dict[tuple, list] = defaultdict(list)
        for r in records:
            f = r.fields
            key = (f.get("vendor_id"), f.get("feed_id"))
            by_feed[key].append(r)
            for fld in f.get("fields", []):
                if not wanted or fld in wanted:
                    by_field[key + (fld,)].append(r)
            for fld in f.get("unencrypted_fields", []):
                if not wanted or fld in wanted:
                    plain[key + (fld,)].append(r)

        findings = []
        for (vendor, feed, fld), recs in sorted(by_field.items()):
            first, last = recs[0], recs[-1]
            c = self.claim(vendor, "receives_field", f"{vendor} receives '{fld}' via {feed}: {len(recs)} batches "
                           f"from {first.ts} to {last.ts}.", [first, last], value=fld, patterns=[fld, feed],
                           event_time=last.ts)
            findings.append(c.model_dump(mode="json") | {"feed_id": feed})
        for (vendor, feed, fld), recs in sorted(plain.items()):
            c = self.claim(vendor, "unencrypted_transfer", f"{feed} sent '{fld}' to {vendor} unencrypted in "
                           f"{len(recs)} batches between {recs[0].ts} and {recs[-1].ts} (the window checked).", [recs[0], recs[-1]],
                           value=fld, patterns=["unencrypted fields"], event_time=recs[0].ts)
            findings.append(c.model_dump(mode="json") | {"feed_id": feed, "first_seen": recs[0].ts,
                                                         "batches": len(recs)})

        if self.k.get("gap_check"):
            for (vendor, feed), recs in sorted(by_feed.items()):
                days = sorted({parse_date(r.ts): r for r in recs if parse_date(r.ts)}.items())
                if len(days) < 3:
                    continue
                normal = statistics.median((b[0] - a[0]).days for a, b in zip(days, days[1:]))
                for (d1, r1), (d2, r2) in zip(days, days[1:]):
                    if (d2 - d1).days > max(3 * normal, normal + 3):
                        c = self.claim(vendor, "log_gap", f"{feed} logs for {vendor} are missing between {d1} and "
                                       f"{d2} ({(d2 - d1).days} days; normally every {normal:g} days).", [r1, r2],
                                       value=f"{feed}:{d1}..{d2}", patterns=[feed])
                        findings.append(c.model_dump(mode="json") | {"feed_id": feed})

        self.artifacts["transfer_findings"] = sorted(findings, key=lambda c: c["claim_id"])
        self.coverage = {"accounted": examined, "in_scope": max(in_scope, examined)}
        if self.level == "L3":
            self.llm_claims(records[-30:], "Flag transfers that look unusual for this vendor's service.",
                            ["unusual_transfer"], (self.vendor_ids() or ["transfers"])[0])


class TransferLogKAgent(_TransferLogAgent):
    agent_id = "transferlog-k"
    targeted = False
    levels = {"L1": {"gap_check": True}, "L2": {"gap_check": True, "verify_rescan": True},
              "L3": {"gap_check": True, "verify_rescan": True}}
    description = "Pulls the vendors' full transfer-log window, then filters (broad, slow on long windows)."


class TransferLogOAgent(_TransferLogAgent):
    agent_id = "transferlog-o"
    targeted = True
    levels = {"L1": {"gap_check": True}, "L2": {"gap_check": True}, "L3": {"gap_check": True}}
    description = "Queries transfer logs by data field first (targeted, fast)."
