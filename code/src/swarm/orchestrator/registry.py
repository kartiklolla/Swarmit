"""Read what the orchestrator needs from P4's data folder (read-only; P4 owns data/).

Used by app.py at integration to build OrchestratorDeps / OrchestratorConfig (P1's wiring from issue #5):
    from swarm.marketplace import AuditLedger, MarketplaceService, Registry
    ledger = AuditLedger()              # one hash chain per investigation, shared by P1, P2 and P4
    market = MarketplaceService(Registry.from_registry_dir("data/registry"), ledger)
    gateway = Gateway(ledger)           # P4's gateway logs to the same ledger
    settings = load_settings()
    config = OrchestratorConfig(asof=settings["as_of"], domain=settings["domain"])
    deps = OrchestratorDeps(marketplace=market, audit=ledger, host=..., gateway=gateway,
                            cards=market.card, checkpoint=ledger.checkpoint, llm=...,
                            entity_index=load_entity_index(), sources=load_sources(),
                            discovery_entities=load_vendor_ids(),
                            tokenize=p4_tokenizer(gateway), seal_vault=gateway.seal)

Never reads eval/: expected outcomes are evaluation-only (Challenge Overview §3; a test enforces this).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import yaml

from swarm.contracts import Capability

DATA = Path(__file__).resolve().parents[4] / "data"


def load_entity_index(data_dir: Path = DATA) -> dict[str, str]:
    """Lowercased name / alias / ID -> entity ID, from data/evidence/entities.jsonl.
    An alias claimed by two entities is dropped (ambiguous, so never silently guessed)."""
    owners: dict[str, set[str]] = {}
    for line in (Path(data_dir) / "evidence" / "entities.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        f = rec.get("fields", {})
        for alias in [rec["id"], f.get("name"), *f.get("aliases", [])]:
            if alias:
                owners.setdefault(alias.strip().lower(), set()).add(rec["id"])
    return {alias: ids.pop() for alias, ids in sorted(owners.items()) if len(ids) == 1}


def load_vendor_ids(data_dir: Path = DATA) -> list[str]:
    """Every vendor's ID: the scope for discovery questions that name no vendor ("has any other vendor...")."""
    ids = []
    for line in (Path(data_dir) / "evidence" / "entities.jsonl").read_text().splitlines():
        if line.strip():
            rec = json.loads(line)
            if rec.get("fields", {}).get("type") == "vendor":
                ids.append(rec["id"])
    return sorted(ids)


def load_capabilities(data_dir: Path = DATA) -> list[Capability]:
    """The catalogue as P4 wrote it (P1's marketplace serves the same list at runtime)."""
    doc = yaml.safe_load((Path(data_dir) / "registry" / "capabilities.yaml").read_text())
    return [Capability(**{k: c[k] for k in ("id", "description", "consumes", "produces")})
            for c in doc["capabilities"]]


def load_sources(data_dir: Path = DATA) -> list[dict]:
    """Evidence-source catalogue for the planner prompt: tool, source, data class, args. No contents."""
    doc = yaml.safe_load((Path(data_dir) / "registry" / "tools.yaml").read_text())
    return [{"tool": name, "source": t["source"], "data_class": t["data_class"], "args": t["args"]}
            for name, t in sorted(doc["tools"].items())]


def load_settings(data_dir: Path = DATA) -> dict:
    """as_of, domain, demo requester/reviewer, and scenario objectives (inputs only) from scenarios.yaml."""
    doc = yaml.safe_load((Path(data_dir) / "scenarios.yaml").read_text())
    return {"as_of": str(doc["as_of"]), "domain": doc["domain"], "requester": doc.get("requester"),
            "reviewer": doc.get("reviewer"),
            "scenarios": {s["id"]: " ".join(s["objective"].split()) for s in doc.get("scenarios", [])}}


def p4_tokenizer(gateway) -> Callable[[str, str], str]:
    """Adapter: we call tokenize(text, root_id); P4's gateway is tokenize(investigation_id, text)."""
    return lambda text, root_id: gateway.tokenize(root_id, text)
