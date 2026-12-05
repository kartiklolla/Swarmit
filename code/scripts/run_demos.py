"""Run the demo scenarios end to end with the real parts: P2 orchestrator, P1 marketplace, P3 agents in
subprocesses, P4 gateway and data, and the LLM configured in .env (planner + L3 agents, through the gateway).

    python code/scripts/run_demos.py            # S1 S1B S2 S3 S4, in demo order
    python code/scripts/run_demos.py S2         # one scenario
    python code/scripts/run_demos.py "Is Meridian KYC's SOC 2 report current?"   # any free-text prompt

The human is scripted: upgrades approved, restricted-data requests denied, final review approved.
With no LLM_API_KEY the run is deterministic; L3 replays recorded answers from LLM_CACHE_DIR, if any.
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "code" / "src"))

from swarm.app import build, load_env  # noqa: E402  (the same wiring as the HTTP API)
from swarm.orchestrator.orchestrator import OutOfDomain  # noqa: E402


async def run(scenarios: list[str]) -> None:
    s = build()
    orch, settings, llm = s.orch, s.settings, s.llm
    print(f"LLM: {llm.model or '(no model)'} at {llm.base_url or '(no endpoint)'}, "
          f"key {'set' if llm.api_key else 'NOT set'}, cache {llm.cache_mode} in {llm.cache_dir}")

    for sid in scenarios:
        t0, calls0 = time.time(), llm.live_calls
        objective = settings["scenarios"].get(sid, sid)  # a scenario ID, or the prompt itself
        try:
            # S1B is demo 1b, the consistency rerun: same swarm and hash, scores not settled (#13)
            inv = await orch.investigate(objective, settings["requester"], consistency_check=sid == "S1B")
        except OutOfDomain as e:
            print(f"\n== {sid!r}: refused: {e}")
            continue
        while orch.get(inv)["state"] not in ("IN_REVIEW", "HALTED", "DISSOLVED"):
            for r in orch.open_requests(inv):
                if r.kind != "final_review":
                    decision = "approve" if r.kind == "upgrade_approval" else "deny"
                    print(f"  human: {decision} {r.kind} {r.payload.get('to') or r.payload.get('resource') or ''}")
                    await orch.answer(r.request_id, decision, settings["reviewer"])
            await asyncio.sleep(0.05)
        g = orch.get(inv)
        if g["state"] == "IN_REVIEW":
            await orch.review(inv, "approve", settings["reviewer"], "ok", insight_hash=g["insight_hash"])
            await orch.wait(inv, timeout=30)
            g = orch.get(inv)
        print(f"\n== {sid if sid in settings['scenarios'] else repr(sid)}: {g['state']} in {time.time() - t0:.1f}s, live LLM calls {llm.live_calls - calls0}, "
              f"decision hash {(g['decision_hash'] or '')[:12]}" + (f", error {g['error']}" if g["error"] else ""))
        for o in orch.swarms[inv].outcomes:
            gr = o["grade"] or {}
            reasons = "; ".join((gr.get("reasons") or [])[:2])
            print(f"  {o['capability']:32} {o['listing'][0]}:{o['listing'][1]}  passed={o['passed']} r={o['r']}"
                  + (f"  violations={o['violations']}" if o["violations"] else "") + (f"  [{reasons}]" if reasons else ""))
        insight = g["insight"] or {}
        print(f"  insight: {len(insight.get('findings') or [])} findings, confidence {insight.get('confidence')}")
        if sid not in settings["scenarios"]:  # free text: show what the orchestrator understood and found
            spec = g["spec"] or {}
            print(f"  understood: entities {spec.get('entity_ids')}, window {spec.get('time_window')}, "
                  f"outputs {spec.get('requested_outputs')}")
            for f in (insight.get("findings") or [])[:6]:
                print(f"  - {f.get('statement', '')[:150]}")


if __name__ == "__main__":
    load_env()
    asyncio.run(run(sys.argv[1:] or ["S1", "S1B", "S2", "S3", "S4"]))
