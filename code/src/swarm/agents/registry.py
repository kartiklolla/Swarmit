"""Which code runs for which agent_id. P4's agent cards must use these agent_ids.

The three card-only agents (LegalCounsel, CardVendor Analyst, PolicyWatch) are deliberately absent:
they are never eligible, so they have no executor.
"""
from __future__ import annotations

import importlib
from pathlib import Path

from swarm.contracts import sha256_hex

REGISTRY: dict[str, str] = {
    "taxonomy": "swarm.agents.taxonomy:TaxonomyAgent",
    "kg": "swarm.agents.kg:KGAgent",
    "contract-reader": "swarm.agents.contract_reader:ContractReaderAgent",
    "transferlog-k": "swarm.agents.transfer_log:TransferLogKAgent",
    "transferlog-o": "swarm.agents.transfer_log:TransferLogOAgent",
    "assessment-reader": "swarm.agents.assessment_reader:AssessmentReaderAgent",
    "fourth-party": "swarm.agents.fourth_party:FourthPartyAgent",
    "policy": "swarm.agents.policy:PolicyAgent",
    "risk-analysis": "swarm.agents.risk_analysis:RiskAnalysisAgent",
    "challenge": "swarm.agents.challenge:ChallengeAgent",
    "quickcount": "swarm.agents.exposure:QuickCountAgent",
    "exposure-calc": "swarm.agents.exposure:ExposureCalcAgent",
}

_ALLOWED_PREFIX = "swarm.agents."
_HERE = Path(__file__).parent


def load(target: str):
    """Import 'module:Class'. Only code inside swarm.agents may be loaded as an agent."""
    module, _, cls = target.partition(":")
    if not module.startswith(_ALLOWED_PREFIX) or not cls:
        raise ValueError(f"refusing to load agent code from {target!r}")
    return getattr(importlib.import_module(module), cls)


def code_hash(target: str) -> str:
    """sha256 over the agent's module plus the shared base and runner (what actually executes)."""
    module = target.partition(":")[0]
    files = [_HERE / (module.rsplit(".", 1)[1] + ".py"), _HERE / "base.py", _HERE / "runner.py"]
    return sha256_hex(b"".join(f.read_bytes() for f in files if f.exists()))


def describe_agents() -> list[dict]:
    """Card fields the code knows (capability, consumes, produces, tools, levels, code_hash).
    P4 can build agent cards from this; vendor, cost, SLA, permissions and health stay P4's call."""
    out = []
    for agent_id, target in REGISTRY.items():
        cls = load(target)
        out.append({"agent_id": agent_id, "capabilities": [cls.capability], "consumes": list(cls.consumes),
                    "produces": list(cls.produces), "tools": list(cls.tools),
                    "levels": {lv: {"kind": "llm" if lv == "L3" else "deterministic", "knobs": knobs}
                               for lv, knobs in cls.levels.items()},
                    "code_hash": code_hash(target), "description": cls.description})
    return out
