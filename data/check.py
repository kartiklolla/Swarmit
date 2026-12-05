"""Validates the synthetic dataset (docs/PLAN.md §2.1, Challenge Overview §3-4).

    python data/check.py        # exit 1 on any failure

Checks schemas against swarm.contracts, foreign keys, and every required element.
Reads eval/expected_outcomes.yaml: allowed here (tooling), never in runtime code.
"""
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "code" / "src"))
from swarm.contracts import AgentCard, Capability, EvidenceRecord  # noqa: E402

DATA, EVAL = ROOT / "data", ROOT / "eval" / "expected_outcomes.yaml"


def load():
    reg = {n: yaml.safe_load((DATA / "registry" / f"{n}.yaml").read_text())
           for n in ("capabilities", "agents", "tools", "access", "seed_scores")}
    ev = {p.stem: [json.loads(line) for line in p.open()] for p in sorted((DATA / "evidence").glob("*.jsonl"))}
    scen = yaml.safe_load((DATA / "scenarios.yaml").read_text())
    expected = yaml.safe_load(EVAL.read_text())
    return reg, ev, scen, expected


def eligible(card: dict, reg: dict) -> str | None:
    """Reason a card can never be selected in this deployment, or None. Mirrors §6.1 static filters."""
    if card["health"] != "up":
        return f"health {card['health']}"
    if reg["capabilities"]["domain"] not in card["domains"]:
        return f"domain {card['domains']}"
    classes = {reg["tools"]["tools"][t]["data_class"] for t in card["tools"]}
    if not classes <= set(reg["access"]["grantable"]):
        return f"needs {sorted(classes - set(reg['access']['grantable']))}"
    return None


def scan_ms(tool: dict, records: list[dict], window: tuple[date, date], field: str | None = None) -> int:
    """Simulated latency rule from tools.yaml; the gateway must compute the same number."""
    inside = [r for r in records if window[0] <= date.fromisoformat(r["ts"]) <= window[1]]
    if field:
        n = sum(field in r["fields"]["fields"] for r in inside)
        return tool["base_ms"] + n * tool["indexed_per_record_ms"]
    return tool["base_ms"] + len(inside) * tool["per_record_ms"]


def checks(reg, ev, scen, expected):
    caps = {c["id"]: c for c in reg["capabilities"]["capabilities"]}
    tools = reg["tools"]["tools"]
    cards = {a["agent_id"]: a for a in reg["agents"]["agents"]}
    by_id = {r["id"]: r for rows in ev.values() for r in rows}
    entity_ids = {r["id"] for r in ev["entities"]} | {r["id"] for r in ev["customers"]}
    as_of = date.fromisoformat(str(scen["as_of"]))
    why_not = {a: eligible(c, reg) for a, c in cards.items()}

    def ok(name, cond, detail=""):
        return name, bool(cond), detail

    # Schemas
    bad = []
    for c in caps.values():
        Capability(**c)
    for c in cards.values():
        try:
            AgentCard(**c)
        except Exception as e:  # noqa: BLE001
            bad.append(f"{c['agent_id']}: {e}")
    for rows in ev.values():
        for r in rows:
            try:
                EvidenceRecord(**r)
            except Exception as e:  # noqa: BLE001
                bad.append(f"{r.get('id')}: {e}")
    yield ok("schemas match contracts", not bad, "; ".join(bad[:3]))
    yield ok("evidence ids unique", sum(map(len, ev.values())) == len(by_id))

    # Foreign keys
    missing = {f"{a}->{c}" for a, card in cards.items() for c in card["capabilities"] if c not in caps}
    missing |= {f"{a}->{t}" for a, card in cards.items() for t in card["tools"] if t not in tools}
    missing |= {f"{t}->{s['source']}" for t, s in tools.items() if s["source"] not in ev}
    missing |= {f"{t}->{s['data_class']}" for t, s in tools.items() if s["data_class"] not in reg["access"]["classes"]}
    missing |= {f"{a}->seed_scores" for a in cards if a not in reg["seed_scores"]}
    missing |= {f"{r['id']}->{e}" for rows in ev.values() for r in rows for e in r["entity_ids"] if e not in entity_ids}
    missing |= {f"{a}: perm for {t}" for a, card in cards.items() for t in card["tools"]
                if tools[t]["permission"] not in card["permissions"]}
    yield ok("foreign keys resolve", not missing, ", ".join(sorted(missing)[:5]))

    produced = {t for c in caps.values() for t in c["produces"]}
    supplied = set(reg["capabilities"]["intake_types"]) | set(reg["capabilities"]["builtin_types"])
    unfed = {t for c in caps.values() for t in c["consumes"] if t not in produced | supplied}
    yield ok("capability types close", not unfed, str(unfed))

    # Registry requirements (Challenge Overview §4)
    per_cap = {c: [a for a, card in cards.items() if c in card["capabilities"] and not why_not[a]] for c in caps}
    yield ok("overlapping agents (>=2 capabilities with >=2 eligible)", sum(len(v) >= 2 for v in per_cap.values()) >= 2)
    reasons = {r.split()[0] for r in why_not.values() if r}
    yield ok("ineligible agents: health, domain and permission", {"health", "domain", "needs"} <= reasons, str(reasons))
    gaps = [c for c, v in per_cap.items() if not v and any(c in card["capabilities"] for card in cards.values())]
    yield ok("capability gap exists", gaps == expected["S1"]["capability_gaps"], str(gaps))
    yield ok("card-only decoys stay ineligible", all(why_not[a] for a, c in cards.items() if c["code_hash"] == "n/a"))

    # Domain evidence requirements
    hyps = expected["S1"]["hypotheses"]
    refs = [e for h in hyps.values() for k in ("supporting", "refuting") for e in h.get(k, [])]
    yield ok(">1 hypothesis with real evidence", len(hyps) >= 2 and all(e in by_id for e in refs),
             str([e for e in refs if e not in by_id]))
    noise = expected["S1"]["noise"] + expected["S1"]["false_leads"]
    yield ok("noise and false leads present", len(noise) >= 5 and all(e in by_id for e in noise))

    fd3_days = {r["ts"] for r in ev["transfers"] if r["fields"]["feed_id"] == "FD-3"}
    gap = [d.isoformat() for d in (date(2026, 1, 5) + timedelta(n) for n in range(14))]
    soc2 = [r for r in ev["assessments"] if "V-07" in r["entity_ids"] and "SOC 2" in r["text"]]
    soc2_lapsed = all(date.fromisoformat(r["ts"]) + timedelta(365) < as_of for r in soc2)
    yield ok("missing evidence (FD-3 log gap, lapsed SOC 2)", not fd3_days & set(gap) and soc2 and soc2_lapsed)

    plain_dob = [r for r in ev["transfers"] if r["fields"]["feed_id"] == "FD-3" and "dob" in r["fields"]["unencrypted_fields"]]
    yield ok("contradiction: attested encryption vs unencrypted dob",
             "encrypted in transit" in by_id["AS-07-Q25"]["text"] and plain_dob)
    conflict = expected["S1"]["conflicts"][0]
    yield ok("conflicting outputs have evidence on both sides",
             all(e in by_id for side in ("side_a", "side_b") for e in conflict[side]["evidence"]))

    restricted = {t for t, s in tools.items() if s["data_class"] not in reg["access"]["grantable"]}
    rows_ok = all(r["classification"] == tools[t]["data_class"] for t in restricted for r in ev[tools[t]["source"]])
    yield ok("restricted resources exist and are classified", len(restricted) >= 1 and rows_ok, str(restricted))

    in_graph = {e for r in ev["graph"] for e in r["entity_ids"]}
    in_contract = any("PrintNest" in r["text"] and "V-07" in r["entity_ids"] for r in ev["contracts"])
    yield ok("runtime-only condition: PrintNest only in a Cobalt contract clause", "FP-01" not in in_graph and in_contract)

    names = [r["fields"]["name"] for r in ev["customers"]]
    pii_text = [r["id"] for src in ("incidents", "notices", "assessments", "changes") for r in ev[src]
                if any(n in r["text"] for n in names)]
    yield ok("customer names appear in free text (tokenizer has work)", pii_text, str(pii_text))

    # Timeout / slow agent (demo 1 passes, demo 4 aborts K, O passes)
    xfer, sla = tools["transfers.search"], cards["transferlog-k"]["levels"]["L1"]["sla_ms"]
    k_demo1 = scan_ms(xfer, ev["transfers"], (as_of - timedelta(90), as_of - timedelta(1)))
    year = tuple(date.fromisoformat(str(d)) for d in expected["S4"]["window"])
    k_demo4 = scan_ms(xfer, ev["transfers"], year)
    o_demo4 = scan_ms(xfer, ev["transfers"], year, field="dob")
    yield ok("timeout: K fine on 90 days, aborted on 12 months; O within SLA",
             k_demo1 <= sla and k_demo4 > 2 * sla and o_demo4 <= sla,
             f"K90={k_demo1}ms K365={k_demo4}ms O365={o_demo4}ms SLA={sla}ms")

    # Analytical inputs must not reveal the answers (Challenge Overview §4): registry files, comments included,
    # name no scenario vendor and carry no outcome hints.
    words = {w for r in ev["entities"] if r["fields"]["type"] in ("vendor", "fourth_party")
             for w in [r["id"], r["fields"]["name"], *r["fields"]["aliases"]]}
    words |= {"demo", "decoy", "false lead", "outrank", "expected", "scenario"}
    hints = sorted({f"{p.name}: {w}" for p in (DATA / "registry").glob("*.yaml")
                    for w in words if re.search(rf"\b{re.escape(w.lower())}", p.read_text().lower())})
    yield ok("registry reveals no scenario entities or outcomes", not hints, ", ".join(hints))

    # Scenarios
    ids = [s["id"] for s in scen["scenarios"]]
    leaked = [a for s in scen["scenarios"] for a in cards if a in s["objective"].lower()]
    yield ok(">=3 scenarios, no agent names in inputs", len(ids) >= 3 and not leaked, str(leaked))
    yield ok("every scenario has expected outcomes", set(ids) == set(expected))


def main() -> int:
    results = list(checks(*load()))
    for name, passed, detail in results:
        print(f"{'✓' if passed else '✗'} {name}" + (f"  [{detail}]" if detail and not passed else ""))
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
