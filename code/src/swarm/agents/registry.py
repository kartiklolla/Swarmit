"""Which code runs for which agent_id. P4's agent cards must use these agent_ids.

The three card-only agents (LegalCounsel, CardVendor Analyst, PolicyWatch) are deliberately absent:
they are never eligible, so they have no executor.
"""
from __future__ import annotations

import ast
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
_SRC = _HERE.parents[1]  # .../code/src, the folder that holds the `swarm` package


def load(target: str):
    """Import 'module:Class'. Only code inside swarm.agents may be loaded as an agent."""
    module, _, cls = target.partition(":")
    if not module.startswith(_ALLOWED_PREFIX) or not cls:
        raise ValueError(f"refusing to load agent code from {target!r}")
    return getattr(importlib.import_module(module), cls)


def _module_file(module: str) -> Path:
    base = _SRC.joinpath(*module.split("."))
    for f in (base.with_suffix(".py"), base / "__init__.py"):
        if f.is_file():
            return f
    raise FileNotFoundError(f"no source file for module {module!r}")


def _swarm_imports(f: Path) -> set[str]:
    """The `swarm.*` modules a source file imports (`from swarm.x import y` may also name a submodule y)."""
    out: set[str] = set()
    for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names if a.name.split(".")[0] == "swarm"}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").split(".")[0] == "swarm":
            out.add(node.module)
            for a in node.names:
                sub = f"{node.module}.{a.name}"
                base = _SRC.joinpath(*sub.split("."))
                if base.with_suffix(".py").is_file() or (base / "__init__.py").is_file():
                    out.add(sub)
    return out


def code_hash(target: str) -> str:
    """sha256 over every swarm source file that runs for this agent: its module, the runner, and everything
    they import from `swarm` (transitively, e.g. FourthParty -> assessment_reader -> base -> contracts).
    A missing file raises instead of being skipped."""
    todo = [target.partition(":")[0], "swarm.agents.runner"]
    seen: dict[str, Path] = {}
    while todo:
        module = todo.pop()
        if module in seen:
            continue
        seen[module] = f = _module_file(module)
        parents = {".".join(module.split(".")[:i]) for i in range(1, module.count(".") + 1)}  # their __init__ runs
        todo.extend((_swarm_imports(f) | parents) - seen.keys())
    files = sorted(set(seen.values()))
    return sha256_hex(b"".join(f.relative_to(_SRC).as_posix().encode() + b"\n" + f.read_bytes() for f in files))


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
