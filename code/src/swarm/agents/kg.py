"""Knowledge-graph agent: maps vendor -> processes -> applications -> feeds -> data types, plus controls.

graph.neighbors returns edges {src, relation, dst, status}; the gateway walks both directions and caps
hops by the card (L1: 1, L2/L3: 2).
L1: edges around the vendor; node types guessed from ID prefixes.
L2: more hops, drops edges that lead off to other vendors (self-check), and looks every node up
    (vendors.get) for its real type, status and the data fields a feed carries.
L3: L2, plus the LLM may name further data types the vendor can reach.
"""
from __future__ import annotations

from swarm.agents.base import BaseAgent

PREFIX_TYPES = [("FP-", "fourth_party"), ("V-", "vendor"), ("FD-", "data_feed"), ("APP-", "application"),
                ("PR-", "process"), ("CTL-", "control"), ("CUST-", "customer")]


def guess_type(node_id: str) -> str:
    return next((t for p, t in PREFIX_TYPES if node_id.startswith(p)), "unknown")


class KGAgent(BaseAgent):
    agent_id = "kg"
    capability = "kg.dependencies"
    consumes = ["entity_set"]
    produces = ["dependency_graph"]
    tools = ["graph.neighbors", "vendors.get"]
    levels = {"L1": {"hops": 1, "lookup_nodes": False}, "L2": {"hops": 2, "lookup_nodes": True},
              "L3": {"hops": 2, "lookup_nodes": True}}
    description = "Builds the vendor's dependency graph."

    def work(self) -> None:
        roots = self.vendor_ids()
        res = self.call("graph.neighbors", entity_ids=roots, hops=int(self.k.get("hops", 1)))
        examined = sorted(res.records, key=lambda r: r.id)
        edges = [e for e in examined if e.fields.get("src") and e.fields.get("dst")]
        if self.k.get("lookup_nodes"):
            # self-check: an edge out to some OTHER vendor (e.g. a control that also covers V-05) is not this
            # vendor's dependency. Fourth parties stay: a vendor's own subcontractors are part of its graph.
            edges = [e for e in edges if not any(
                guess_type(n) == "vendor" and n not in roots for n in (e.fields["src"], e.fields["dst"]))]

        nodes: dict[str, dict] = {}
        for nid in roots + [n for e in edges for n in (e.fields.get("src"), e.fields.get("dst"))]:
            nodes.setdefault(nid, {"id": nid, "type": guess_type(nid), "status": "active"})
        if self.k.get("lookup_nodes") and nodes:
            for r in self.records("vendors.get", vendor_ids=sorted(nodes)):
                n = nodes.get(r.id)
                if n is not None:
                    f = r.fields
                    n.update(type=f.get("type", n["type"]), name=f.get("name"),
                             status=f.get("status", "active"))
                    if f.get("fields"):
                        n["data_fields"] = sorted(f["fields"])

        out_edges = []
        for e in edges:
            f = e.fields
            src, dst, rel, st = f.get("src"), f.get("dst"), f.get("relation"), f.get("status", "active")
            c = self.claim(src, rel, f"{src} {rel} {dst} (status {st}).", [e], value=dst, patterns=[dst, src],
                           event_time=e.ts)
            out_edges.append({"src": src, "dst": dst, "relation": rel, "status": st, "as_of": e.ts,
                              "evidence_id": e.id, "claim_id": c.claim_id})
        for n in nodes.values():
            if n.get("data_fields"):
                rec = self.served.get(n["id"])
                if rec is not None:
                    self.claim(n["id"], "carries_fields", f"{n['id']} carries {', '.join(n['data_fields'])}.", [rec],
                               value=",".join(n["data_fields"]), patterns=[n["id"]])

        self.artifacts["dependency_graph"] = [{
            "roots": roots, "nodes": sorted(nodes.values(), key=lambda n: n["id"]), "edges": out_edges}]
        # every edge served was looked at: kept, or ruled out by the self-check
        self.coverage = {"accounted": len(examined), "in_scope": max(res.total_in_scope, len(examined))}
        if self.level == "L3":
            self.llm_claims([self.served[n] for n in sorted(nodes) if n in self.served] or edges,
                            "Name the customer data types each vendor can reach.", ["can_access_data_type"],
                            (roots or ["graph"])[0])
