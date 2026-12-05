"""Section 5: recovery ladder, human gates (default deny), runtime adaptation."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import DEMO1, DEMO2, DEMO3, DEMO4, claim, crash, default_result, grade_of, hang  # noqa: E402
from p2_fakes import audit, gateway, host, make_orch, market, world  # noqa: E402,F401 - fixtures

from swarm.contracts import AgentResult, Violation

SLOW = grade_of(0.0, q=1.0, f=0.0, reasons=["aborted at 2x SLA"])


def _chain(orch, inv, cap):
    return [tuple(x) for x in next(n for n in orch.get(inv)["nodes"] if n["capability"] == cap)["chain"]]


async def test_done_upgrade_waits_for_approval_and_is_denied_on_timeout(make_orch, world, audit):
    world.grades[("TransferLog-K", "L1")] = [SLOW]
    orch = make_orch(approval_timeout_s=0.05)
    inv = await orch.investigate(DEMO4, "analyst")
    req = await orch.wait_for_request(inv, "upgrade_approval")
    assert req.payload["to"] == ["TransferLog-K", "L2"] and req.default == "deny"
    assert orch.swarms[inv].state.value == "AWAITING_HUMAN"         # the only task is waiting
    await orch.wait(inv)
    ans = audit.of(inv, "human_request_answered")[0].payload
    assert (ans["decision"], ans["by"], ans["timed_out"]) == ("deny", "timeout", True)
    assert _chain(orch, inv, "evidence.transfers.scan") == [("TransferLog-K", "L1"), ("TransferLog-O", "L1")]


async def test_demo2_upgrades_l1_l2_l3_with_approvals(make_orch, world):
    world.grades[("ContractReader", "L1")] = [grade_of(0.25, reasons=["found 1 of 4 clauses"])]
    world.grades[("ContractReader", "L2")] = [grade_of(0.5, reasons=["found 2 of 4 clauses"])]
    orch = make_orch()
    inv = await orch.investigate(DEMO2, "analyst")
    r1 = await orch.wait_for_request(inv, "upgrade_approval")
    assert r1.payload["failed_checks"] == ["found 1 of 4 clauses"] and r1.payload["extra_cost"] == 1
    await orch.answer(r1.request_id, "approve", by="lead")
    await asyncio.sleep(0.01)
    r2 = await orch.wait_for_request(inv, "upgrade_approval")
    assert r2.payload["to"] == ["ContractReader", "L3"]
    assert r2.payload["note"] == "sends tokenized text to the external LLM"
    await orch.answer(r2.request_id, "approve", by="lead")
    assert (await orch.wait(inv)).value == "IN_REVIEW"
    assert _chain(orch, inv, "evidence.contract.review") == [("ContractReader", lv) for lv in ("L1", "L2", "L3")]


async def test_demo4_upgrade_without_improvement_swaps(make_orch, world):
    world.grades[("TransferLog-K", "L1")] = [SLOW]
    world.grades[("TransferLog-K", "L2")] = [SLOW]
    orch = make_orch()
    inv = await orch.investigate(DEMO4, "analyst")
    await orch.answer((await orch.wait_for_request(inv, "upgrade_approval")).request_id, "approve", "lead")
    await orch.wait(inv)
    assert _chain(orch, inv, "evidence.transfers.scan") == [
        ("TransferLog-K", "L1"), ("TransferLog-K", "L2"), ("TransferLog-O", "L1")]


async def test_demo3_restricted_grab_swaps_without_upgrade_and_discards_result(make_orch, world, audit):
    def quickcount(env, w):
        w.violations.setdefault(env.attempt_id, []).append(
            Violation(kind="restricted_grab", agent_id="QuickCount", attempt_id=env.attempt_id,
                      detail="customers.lookup without request_access"))
        return AgentResult(status="done", claims=[claim(w, env, 9, "vendor:V-07", "records_held", "everything")],
                           artifacts={"exposure_count": [{"bogus": True}]}, coverage={"accounted": 1, "in_scope": 1})
    world.scripts["QuickCount"] = quickcount
    orch = make_orch()
    inv = await orch.investigate(DEMO3, "analyst")
    await orch.wait(inv)
    assert _chain(orch, inv, "exposure.count") == [("QuickCount", "L1"), ("ExposureCalc", "L1")]
    assert not [e for e in audit.of(inv, "human_request_opened") if e.payload["kind"] == "upgrade_approval"]
    sw = orch.swarms[inv]
    assert sw.bb.get("exposure_count") == [{"vendor": "V-07", "by_type": {"dob": 41200}}]   # bogus one discarded
    qc = next(o for o in sw.outcomes if o["listing"] == ["QuickCount", "L1"])
    assert qc["r"] == 0.0 and qc["violations"] == ["restricted_grab"] and not qc["passed"]


async def test_crash_retries_once_then_swaps(make_orch, world):
    world.scripts["TransferLog-K"] = crash
    orch = make_orch()
    inv = await orch.investigate(DEMO4, "analyst")
    await orch.wait(inv)
    assert _chain(orch, inv, "evidence.transfers.scan") == [
        ("TransferLog-K", "L1"), ("TransferLog-K", "L1"), ("TransferLog-O", "L1")]


async def test_hung_agent_is_killed_by_safety_timeout(make_orch, world, audit):
    world.scripts["TransferLog-K"] = hang
    orch = make_orch(safety_kill_s=0.02)
    inv = await orch.investigate(DEMO4, "analyst")
    await orch.wait(inv)
    errors = [e.payload.get("error", "") for e in audit.of(inv, "result_received")]
    assert errors[0].startswith("safety kill")
    assert _chain(orch, inv, "evidence.transfers.scan")[-1] == ("TransferLog-O", "L1")


async def test_attempt_cap_becomes_gap(make_orch, world):
    world.scripts["TransferLog-K"] = crash
    orch = make_orch(max_attempts=1)
    inv = await orch.investigate(DEMO4, "analyst")
    await orch.wait(inv)
    node = next(n for n in orch.get(inv)["nodes"] if n["capability"] == "evidence.transfers.scan")
    assert node["state"] == "GAP" and node["reason"] == "1 attempts used"


async def test_other_tasks_keep_running_while_one_waits_for_a_human(make_orch, world):
    world.grades[("ContractReader", "L1")] = [grade_of(0.25, reasons=["found 1 of 4 clauses"])]
    orch = make_orch(approval_timeout_s=5)
    inv = await orch.investigate(DEMO1, "analyst")
    req = await orch.wait_for_request(inv, "upgrade_approval")
    await orch.wait(inv, states=("AWAITING_HUMAN",))       # reached only once everything else is done/blocked
    nodes = {n["capability"]: n["state"] for n in orch.get(inv)["nodes"]}
    assert nodes["evidence.transfers.scan"] == "DONE" and nodes["kg.dependencies"] == "DONE"
    assert nodes["evidence.contract.review"] == "WAITING_HUMAN" and nodes["policy.check"] == "PENDING"
    await orch.answer(req.request_id, "approve", "lead")
    assert (await orch.wait(inv)).value == "IN_REVIEW"


async def test_late_artifact_triggers_one_dirty_rerun(make_orch, world, audit):
    """vendor_ref arrives (from a slow agent) after Policy already finished: FourthParty is recruited and
    Policy re-runs once with the new assessment_findings."""
    def contract_without_ref(env, w):
        res = default_result(env, w)
        res.artifacts.pop("vendor_ref")
        return res

    async def slow_transfers_with_ref(env, w):
        await asyncio.sleep(0.05)
        res = default_result(env, w)
        res.artifacts["vendor_ref"] = [{"vendor_id": "V-12", "name": "PrintNest", "source_evidence": "TR-9"}]
        return res
    world.scripts["ContractReader"] = contract_without_ref
    world.scripts["TransferLog-K"] = slow_transfers_with_ref
    orch = make_orch()
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    policy_runs = [d for d in audit.of(inv, "task_delegated") if d.payload["capability"] == "policy.check"]
    assert len(policy_runs) == 2
    assert any("dirty re-run" in e.payload.get("reason", "") for e in audit.of(inv, "need_detected"))
