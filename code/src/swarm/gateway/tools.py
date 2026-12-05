"""Shared tools over data/evidence (docs/PLAN.md §10.2, data/registry/tools.yaml).

Pure functions: no grants, no tokens. The gateway wraps them with access control.
"""
import json
from pathlib import Path

import yaml

DATA = Path(__file__).resolve().parents[4] / "data"

ENTITY_ARGS = ("vendor_ids", "vendor_id", "entity_ids", "customer_ids")  # values checked against scope


def load(data_dir: Path = DATA) -> tuple[dict, dict, dict]:
    """(tool specs, access policy, evidence rows by source)."""
    tools = yaml.safe_load((data_dir / "registry" / "tools.yaml").read_text())["tools"]
    access = yaml.safe_load((data_dir / "registry" / "access.yaml").read_text())
    evidence = {p.stem: [json.loads(line) for line in p.open()] for p in sorted((data_dir / "evidence").glob("*.jsonl"))}
    return tools, access, evidence


def _list(v) -> list:
    return v if isinstance(v, list) else [v]


def in_window(rec: dict, window) -> bool:
    """window = [start, end], ISO dates, both ends inclusive. Undated rows fall outside any window."""
    return rec["ts"] is not None and str(window[0]) <= rec["ts"] <= str(window[1])


def scan_ms(spec: dict, records: list[dict], args: dict) -> int:
    """Simulated latency (tools.yaml header): base_ms + per_record_ms × records scanned.

    Scanned = every record of the source inside the window, or, when the query filters on the
    tool's `index_on` arg, only the matching ones at indexed_per_record_ms. data/check.py uses this too.
    """
    inside = [r for r in records if not args.get("window") or in_window(r, args["window"])]
    idx = spec.get("index_on")
    if idx and args.get(idx):
        wanted = set(_list(args[idx]))
        n = sum(bool(wanted & set(r["fields"].get(idx, []))) for r in inside)
        return spec["base_ms"] + n * spec["indexed_per_record_ms"]
    return spec["base_ms"] + len(inside) * spec["per_record_ms"]


def _vendor_match(rec: dict, ids: set) -> bool:
    v = rec["fields"].get("vendor_id")
    return v in ids if v else bool(ids & set(rec["entity_ids"]))


def _graph(records: list[dict], start: list[str], hops: int, edge_types) -> list[dict]:
    frontier, seen = set(start), {}
    for _ in range(hops):
        step = [r for r in records if r["id"] not in seen
                and {r["fields"]["src"], r["fields"]["dst"]} & frontier
                and (not edge_types or r["fields"]["relation"] in edge_types)]
        seen |= {r["id"]: r for r in step}
        frontier |= {e for r in step for e in (r["fields"]["src"], r["fields"]["dst"])}
    return list(seen.values())


def search(tool: str, records: list[dict], args: dict) -> list[dict]:
    """Records of the tool's source that match args. Unset args do not filter."""
    if tool == "graph.neighbors":
        return _graph(records, args.get("entity_ids", []), args.get("hops") or 1, args.get("edge_types"))
    out = records
    for k, v in args.items():
        if v in (None, [], ""):
            continue
        if k in ("vendor_ids", "vendor_id"):
            out = [r for r in out if _vendor_match(r, set(_list(v)))]
        elif k in ("entity_ids", "customer_ids"):
            out = [r for r in out if set(_list(v)) & set(r["entity_ids"])]
        elif k in ("ids", "matter_id"):
            out = [r for r in out if r["id"] in _list(v)]
        elif k == "window":
            out = [r for r in out if in_window(r, v)]
        elif k == "fields":
            out = [r for r in out if set(_list(v)) & set(r["fields"].get("fields", []))]
        elif k == "data_types":
            out = [r for r in out if r["fields"].get("data_type") in _list(v)]
        elif k in ("query", "topic"):
            words = str(v).lower().split()
            out = [r for r in out if all(w in r["text"].lower() for w in words)]
    return out
