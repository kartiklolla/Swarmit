"""Taxonomy agent: names the kind of event, e.g. Operational risk > Third-party risk > Vendor data breach.

The taxonomy (taxonomy.get) is a tree: each node's text is "Name: description", `fields.parent` links it up.
Scoring is word overlap between the node's text and what we know about the event, expanded with a small
risk lexicon (e.g. "security incident" -> breach, unauthorised access). Leaf nodes win ties; then node id.

L1: the objective only.
L2: also the vendor's own public statement (notices.search by vendor name), and the class must be supported
    by that statement (self-check); cites both.
L3: L2, plus the LLM may add a classification grounded in the notice.
"""
from __future__ import annotations

import re

from swarm.agents.base import BaseAgent

LEXICON = {  # event words -> words the taxonomy uses
    "security incident": ["breach", "unauthorised", "access", "vendor"],
    "incident": ["breach"],
    "hack": ["breach", "unauthorised", "access"],
    "unauthorised access": ["breach"],
    "unauthorized access": ["breach", "unauthorised"],
    "exposure": ["data", "breach"],
    "subcontract": ["subcontractors", "fourth-party"],
    "encrypt": ["encryption", "transit"],
    "outage": ["process", "delivery"],
}
STOP = {"a", "an", "the", "of", "to", "or", "and", "by", "for", "in", "on", "our", "we", "is", "are", "did", "what",
        "its", "from", "their", "with", "held", "loss", "risk", "data", "bank", "customer"}


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z\-]+", text.lower()) if w not in STOP and len(w) > 2}


def expand(text: str) -> set[str]:
    ws = words(text)
    low = text.lower()
    for k, extra in LEXICON.items():
        if k in low:
            ws |= set(extra)
    return ws


class TaxonomyAgent(BaseAgent):
    agent_id = "taxonomy"
    capability = "risk.taxonomy.classify"
    consumes = ["entity_set", "objective_spec"]
    produces = ["taxonomy_class"]
    tools = ["taxonomy.get", "notices.search"]
    levels = {"L1": {"use_notices": False}, "L2": {"use_notices": True}, "L3": {"use_notices": True}}
    description = "Classifies the event against the bank's risk taxonomy."

    def work(self) -> None:
        nodes = {r.id: r for r in self.records("taxonomy.get")}
        parents = {r.fields.get("parent") for r in nodes.values()}
        notices = []
        if self.k.get("use_notices"):
            for v in self.vendor_ids():
                name = self.vendor_name(v)
                if name:
                    notices += [n for n in self.records("notices.search", query=name, window=self.window())
                                if v in n.entity_ids]
        event = expand(self.env.objective)
        corroboration = set().union(*(expand(n.text) for n in notices)) if notices else set()

        ranked = []
        for node in nodes.values():
            nw = words(node.text)
            hit = nw & (event | corroboration)
            if self.k.get("use_notices") and notices and not (nw & corroboration):
                continue  # L2 self-check: the vendor's own statement must support the class
            if hit:
                leaf = node.id not in parents
                ranked.append((-len(hit), not leaf, node.id, node, sorted(hit)))
        self.coverage = {"accounted": 1 if ranked else 0, "in_scope": 1}
        if not ranked:
            self.artifacts["taxonomy_class"] = []
            return
        ranked.sort(key=lambda t: t[:3])
        _, _, code, node, hit = ranked[0]
        path, cur = [], node
        while cur is not None:
            path.insert(0, cur.text.split(":")[0].strip())
            cur = nodes.get(cur.fields.get("parent"))
        subject = (self.vendor_ids() or ["objective"])[0]
        c = self.claim(subject, "classified_as", f"The event is classified as {' > '.join(path)} ({code}).",
                       [node, *notices[:1]], value=code, patterns=[re.escape(w) for w in hit])
        self.artifacts["taxonomy_class"] = [{"code": code, "path": path, "matched_terms": hit,
                                             "claim_id": c.claim_id}]
        if self.level == "L3":
            self.llm_claims(notices, "Classify the vendor's incident into one taxonomy node id from: "
                            + ", ".join(sorted(nodes)) + ".", ["classified_as"], subject)
