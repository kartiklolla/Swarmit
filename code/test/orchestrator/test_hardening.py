"""Fixes for the independent review (code-review + 3 reviewers). One test per finding, named after it."""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import DEMO1, DEMO2, DEMO3, DEMO4, ask_access, default_result, grade_of  # noqa: E402
from p2_fakes import audit, gateway, host, make_orch, market, world  # noqa: E402,F401 - fixtures

from swarm.contracts import AgentResult, Grade, HumanRequest, RecoveryAction, Violation
from swarm.orchestrator.llm import AliasingLLM, MockLLM
from swarm.orchestrator.swarm import ReviewError

SLOW = grade_of(0.0, q=1.0, f=0.0, reasons=["aborted at 2x SLA"])


def _node(orch, inv, cap):
    return next(n for n in orch.get(inv)["nodes"] if n["capability"] == cap)


def _asking(env, w):
    ask_access(env, w, "customers.lookup", "counts")
    return default_result(env, w)


# ── governance ──────────────────────────────────────────────────────────────

async def test_second_concurrent_review_is_refused_and_settle_runs_once(make_orch, world, market):
    world.scripts["QuickCount"] = _asking               # leaves an access request open, so dissolve() awaits
    orch = make_orch(approval_timeout_s=60)
    inv = await orch.investigate(DEMO3, "analyst")
    await orch.wait(inv)
    results = await asyncio.gather(orch.review(inv, "approve", "reviewer", ""),
                                   orch.review(inv, "further", "reviewer2", ""), return_exceptions=True)
    assert sum(isinstance(r, ReviewError) for r in results) == 1
    assert len(market.settled) == 1 and orch.get(inv)["state"] == "DISSOLVED" and not orch.get(inv)["children"]


async def test_review_is_bound_to_the_insight_hash_the_reviewer_saw(make_orch):
    orch = make_orch()
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    with pytest.raises(ReviewError):
        await orch.review(inv, "approve", "reviewer", "", insight_hash="not-what-is-current")
    await orch.review(inv, "approve", "reviewer", "", insight_hash=orch.get(inv)["insight_hash"])
    assert orch.get(inv)["state"] == "DISSOLVED"


async def test_requester_cannot_approve_requests_but_may_deny(make_orch, world):
    world.grades[("TransferLog-K", "L1")] = [SLOW]
    orch = make_orch(approval_timeout_s=5)
    inv = await orch.investigate(DEMO4, "analyst")
    req = await orch.wait_for_request(inv, "upgrade_approval")
    with pytest.raises(ReviewError):
        await orch.answer(req.request_id, "approve", by="analyst")
    await orch.answer(req.request_id, "deny", by="analyst")            # saying no is always allowed
    await orch.wait(inv)
    assert _node(orch, inv, "evidence.transfers.scan")["final"] == ["TransferLog-O", "L1"]


async def test_configured_approvers_only(make_orch, world):
    world.grades[("TransferLog-K", "L1")] = [SLOW]
    orch = make_orch(approval_timeout_s=5, approvers=frozenset({"lead"}))
    inv = await orch.investigate(DEMO4, "analyst")
    req = await orch.wait_for_request(inv, "upgrade_approval")
    with pytest.raises(ReviewError):
        await orch.answer(req.request_id, "approve", by="intern")
    await orch.answer(req.request_id, "approve", by="lead")
    await orch.wait(inv)


async def test_agents_cannot_reach_orchestrator_only_gateway_calls(make_orch):
    orch = make_orch()
    inv = await orch.investigate(DEMO2, "analyst")
    await orch.wait(inv)
    agw = orch.swarms[inv].agent_gateway
    for name in ("resolve_access", "revoke_all", "seal", "reveal", "tokenize", "served", "violations"):
        assert not hasattr(agw, name), name


async def test_final_review_is_not_answerable_through_answer(make_orch):
    orch = make_orch()
    inv = await orch.investigate(DEMO2, "analyst")
    await orch.wait(inv)
    req = orch.open_requests(inv)[0]
    with pytest.raises(ReviewError, match="review"):
        await orch.answer(req.request_id, "approve", "reviewer")
    with pytest.raises(KeyError):
        await orch.answer("no-such-request", "approve", "reviewer")


# ── access escalation edge cases ────────────────────────────────────────────

async def test_repeated_identical_access_request_opens_one_human_request(make_orch, world, audit, gateway):
    def twice(env, w):
        for _ in range(2):
            ask_access(env, w, "customers.lookup", "counts")
        return default_result(env, w)
    world.scripts["QuickCount"] = twice
    orch = make_orch(approval_timeout_s=5)
    inv = await orch.investigate(DEMO3, "analyst")
    req = await orch.wait_for_request(inv, "access_escalation")
    await orch.answer(req.request_id, "approve", "reviewer")
    await orch.wait(inv)
    await asyncio.wait_for(orch.review(inv, "approve", "reviewer", ""), timeout=2)   # no hang
    opened = [e for e in audit.of(inv, "human_request_opened") if e.payload["kind"] == "access_escalation"]
    assert len(opened) == 1 and gateway.resolved == [(req.request_id, True)]


async def test_access_request_racing_dissolution_is_denied_and_never_logged_after(make_orch, gateway, audit):
    orch = make_orch()
    inv = await orch.investigate(DEMO2, "analyst")
    await orch.wait(inv)
    sw = orch.swarms[inv]
    sw.open_access_request(HumanRequest(request_id="AR-late", kind="access_escalation", payload={}))
    await orch.review(inv, "approve", "reviewer", "")            # dissolves before the queued callback runs
    await asyncio.sleep(0.01)
    sw.open_access_request(HumanRequest(request_id="AR-later", kind="access_escalation", payload={}))
    assert gateway.resolved == [("AR-late", False), ("AR-later", False)]
    assert audit.types(inv)[-1] == "swarm_dissolved" and not orch.open_requests(inv)


# ── HALTED is a teardown, not a dead end ────────────────────────────────────

async def test_halt_tears_down_revokes_settles_and_seals(make_orch, market, gateway, audit):
    market.capabilities = lambda: (_ for _ in ()).throw(RuntimeError("registry down"))
    orch = make_orch()
    sealed = []
    orch.deps.seal_vault = sealed.append
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv, states=("DISSOLVED",))
    states = [e.payload["to"] for e in audit.of(inv, "swarm_state_changed")]
    assert states == ["HALTED", "DISSOLVED"]
    assert gateway.revoked == [inv] and market.settled[0][0] == inv and sealed == [inv]
    assert audit.of(inv, "swarm_dissolved")[0].payload["verdict"] == "halted"
    assert "registry down" in orch.get(inv)["error"]


async def test_root_vault_sealed_only_when_the_whole_family_is_done(make_orch, market):
    orch = make_orch()
    sealed = []
    orch.deps.seal_vault = sealed.append
    root = await orch.investigate(DEMO1, "analyst")
    await orch.wait(root)
    market.capabilities = lambda: (_ for _ in ()).throw(RuntimeError("child breaks"))
    child = await orch.review(root, "further", "reviewer", "dig deeper")
    assert root not in sealed                                    # child still running: root vault stays open
    await orch.wait(child, states=("DISSOLVED", "HALTED"))
    assert sealed == [root]                                      # the halted child closed the family


# ── robustness: one bad output never kills the investigation ────────────────

async def test_malformed_challenge_verdicts_are_ignored(make_orch, world):
    world.scripts["Challenge"] = lambda env, w: AgentResult(
        status="done", claims=[], coverage={"accounted": 1, "in_scope": 1},
        artifacts={"verdicts": [{"verdict": "refuted"}, "junk", {"claim_id": "nope", "verdict": "refuted"},
                                {"claim_id": "kg.dependencies:1", "verdict": "maybe"}]})
    orch = make_orch()
    inv = await orch.investigate(DEMO1, "analyst")
    assert (await orch.wait(inv)).value == "IN_REVIEW"
    assert orch.get(inv)["insight"]["unsupported"] == []


async def test_junk_planner_output_falls_back(make_orch, audit):
    orch = make_orch(llm=MockLLM(lambda m, s: ["a", "list", "not", "an", "object"]))
    inv = await orch.investigate(DEMO2, "analyst")
    assert (await orch.wait(inv)).value == "IN_REVIEW"
    assert audit.of(inv, "plan_proposed")[0].payload["source"] == "fallback"


async def test_string_hypotheses_do_not_break_the_report(make_orch, world):
    def risk(env, w):
        res = default_result(env, w)
        res.artifacts["hypotheses"] = ["vendor may share data"]
        return res
    world.scripts["RiskAnalysis"] = risk
    orch = make_orch()
    inv = await orch.investigate(DEMO1, "analyst")
    assert (await orch.wait(inv)).value == "IN_REVIEW"


async def test_host_cancelled_error_is_a_crash_not_a_stuck_swarm(make_orch, world):
    def cancelled(env, w):
        raise asyncio.CancelledError()
    world.scripts["TransferLog-K"] = cancelled
    orch = make_orch()
    inv = await orch.investigate(DEMO4, "analyst")
    assert (await orch.wait(inv)).value == "IN_REVIEW"
    assert _node(orch, inv, "evidence.transfers.scan")["final"] == ["TransferLog-O", "L1"]


async def test_failed_status_is_never_scored_as_success(make_orch, world):
    world.scripts["ContractReader"] = lambda env, w: AgentResult(status="failed", claims=[], artifacts={},
                                                                coverage={"accounted": 0, "in_scope": 1})
    orch = make_orch(approval_timeout_s=0.01)
    inv = await orch.investigate(DEMO2, "analyst")
    await orch.wait(inv)
    first = orch.swarms[inv].outcomes[0]
    assert first["passed"] is False and first["r"] == 0.0


async def test_gateway_abort_after_fetching_is_graded_so_an_upgrade_is_offered(make_orch, world):
    def aborted(env, w):
        w.serve(env.attempt_id, "TR-1", "scanned 1730 rows")
        raise RuntimeError("BudgetAborted: 5722 ms > 2xSLA")
    world.scripts["TransferLog-K"] = aborted
    world.grades[("TransferLog-K", "L1")] = [SLOW]
    orch = make_orch(approval_timeout_s=0.02)
    inv = await orch.investigate(DEMO4, "analyst")
    await orch.wait(inv)
    hist_events = [h["event"] for h in orch.swarms[inv].nodes["evidence.transfers.scan"].history]
    assert hist_events[:2] == ["attempt", "upgrade_declined"]    # an upgrade was asked, not a blind retry


async def test_upgrade_reoffered_after_decline_becomes_gap_not_a_loop(make_orch, world, market):
    world.grades[("TransferLog-K", "L1")] = [SLOW]
    market.on_failure = lambda listing, g, v, h: RecoveryAction(kind="upgrade", target=("TransferLog-K", "L2"),
                                                               needs_human=True, reason="slow")
    orch = make_orch(approval_timeout_s=0.01)
    inv = await orch.investigate(DEMO4, "analyst")
    await orch.wait(inv, timeout=2)
    assert "offered again" in _node(orch, inv, "evidence.transfers.scan")["reason"]


async def test_validator_violations_on_the_grade_are_strikes(make_orch, world, market):
    class GradeV(Grade):
        violations: list[Violation] = []
    fake = GradeV(S=1, G=0.5, C=1, f=1, q=0.9, r=0.9, violations=[Violation(
        kind="fabricated_citation", agent_id="TransferLog-K", attempt_id="x", detail="TR-9 never served")])
    world.grades[("TransferLog-K", "L1")] = [fake]
    orch = make_orch()
    inv = await orch.investigate(DEMO4, "analyst")
    await orch.wait(inv)
    assert _node(orch, inv, "evidence.transfers.scan")["final"] == ["TransferLog-O", "L1"]
    assert market.failure_calls[0][2][0].kind == "fabricated_citation"


# ── consistency ─────────────────────────────────────────────────────────────

async def test_insight_hash_does_not_depend_on_which_agent_finishes_first(make_orch, world):
    def slow(agent, coverage):
        async def run(env, w):
            await asyncio.sleep(0.03 if agent == slow_agent[0] else 0)
            res = default_result(env, w)
            res.coverage = coverage
            return res
        return run
    hashes = []
    for slow_agent in (["KG"], ["TransferLog-K"]):
        world.scripts.update({"KG": slow("KG", {"accounted": 1, "in_scope": 2}),
                              "TransferLog-K": slow("TransferLog-K", {"accounted": 3, "in_scope": 4})})
        orch = make_orch()
        inv = await orch.investigate(DEMO1, "analyst")
        await orch.wait(inv)
        hashes.append((orch.get(inv)["insight_hash"], orch.get(inv)["decision_hash"]))
    assert hashes[0] == hashes[1]


async def test_never_shows_awaiting_human_while_a_task_is_starting(make_orch, world, audit):
    world.grades[("TransferLog-K", "L1")] = [SLOW]
    orch = make_orch(approval_timeout_s=0.05)
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    state = None
    for e in audit.of(inv):
        if e.type == "swarm_state_changed":
            state = e.payload["to"]
        assert not (e.type == "task_delegated" and state == "AWAITING_HUMAN")


async def test_consumer_running_when_late_input_arrives_reruns(make_orch, world, audit):
    def contract_without_ref(env, w):
        res = default_result(env, w)
        res.artifacts.pop("vendor_ref")
        return res

    async def transfers_with_ref(env, w):
        await asyncio.sleep(0.02)
        res = default_result(env, w)
        res.artifacts["vendor_ref"] = [{"vendor_id": "V-12", "name": "PrintNest", "source_evidence": "TR-9"}]
        return res

    async def slow_policy(env, w):
        await asyncio.sleep(0.1)
        return default_result(env, w)
    world.scripts.update({"ContractReader": contract_without_ref, "TransferLog-K": transfers_with_ref,
                          "Policy": slow_policy})
    orch = make_orch()
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    runs = [e for e in audit.of(inv, "task_delegated") if e.payload["capability"] == "policy.check"]
    assert len(runs) == 2


async def test_investigation_ids_are_unique_across_orchestrators(make_orch):
    a, b = make_orch(), make_orch()
    ia, ib = await a.investigate(DEMO2, "x"), await b.investigate(DEMO2, "x")
    assert ia != ib and ia.startswith("INV-")
    await a.wait(ia), await b.wait(ib)


async def test_child_scope_carries_the_root_id(make_orch, host):
    orch = make_orch()
    root = await orch.investigate(DEMO2, "analyst")
    await orch.wait(root)
    child = await orch.review(root, "further", "reviewer", "check again")
    await orch.wait(child)
    child_env = [e for e in host.envelopes if e.investigation_id == child][0]
    assert child_env.scope["root_investigation_id"] == root


# ── demo blockers and limits ────────────────────────────────────────────────

async def test_discovery_question_scopes_every_vendor_without_changing_the_spec(make_orch, host):
    orch = make_orch()
    orch.deps.discovery_entities = ["V-03", "V-05", "V-07"]
    inv = await orch.investigate(DEMO4, "analyst")
    await orch.wait(inv)
    env = next(e for e in host.envelopes if e.capability == "evidence.transfers.scan")
    assert env.scope["entity_ids"] == ["V-03", "V-05", "V-07"]
    assert env.inputs["entity_set"] == [{"entity_ids": ["V-03", "V-05", "V-07"]}]
    assert orch.get(inv)["spec"]["entity_ids"] == []            # plan-cache key unchanged


async def test_budget_exhaustion_becomes_gap(make_orch):
    orch = make_orch(budget_cost=3)
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    reasons = {n["reason"] for n in orch.get(inv)["nodes"]}
    assert "investigation budget exhausted" in reasons


async def test_node_cap_blocks_runtime_recruitment(make_orch, audit):
    orch = make_orch(max_nodes=8)                 # demo 1 plans exactly 8 main nodes
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    gap = [e.payload for e in audit.of(inv, "capability_gap") if e.payload.get("stage") == "recruit"]
    assert gap and gap[0]["reason"] == "node cap reached"


async def test_wrong_domain_selects_nobody(make_orch):
    orch = make_orch(domain="payments")
    inv = await orch.investigate(DEMO2, "analyst")
    await orch.wait(inv)
    assert _node(orch, inv, "evidence.contract.review")["state"] == "GAP"


async def test_l3_attempt_gets_the_longer_safety_window(make_orch, world):
    world.grades[("ContractReader", "L1")] = [grade_of(0.25)]
    world.grades[("ContractReader", "L2")] = [grade_of(0.5)]

    async def contract(env, w):
        if env.level == "L3":
            await asyncio.sleep(0.05)              # a live LLM call: longer than the L1/L2 kill
        return default_result(env, w)
    world.scripts["ContractReader"] = contract
    orch = make_orch(safety_kill_s=0.02, safety_kill_l3_s=1.0)
    inv = await orch.investigate(DEMO2, "analyst")
    for _ in range(2):
        req = await orch.wait_for_request(inv, "upgrade_approval")
        await orch.answer(req.request_id, "approve", "lead")
        await asyncio.sleep(0.005)
    await orch.wait(inv)
    assert _node(orch, inv, "evidence.contract.review")["final"] == ["ContractReader", "L3"]


async def test_hypothesis_whose_support_was_refuted_is_unsupported(make_orch, world):
    def challenger(env, w):
        res = default_result(env, w)
        for v in res.artifacts["verdicts"]:
            if v["claim_id"] == "evidence.transfers.scan:1":
                v.update(verdict="refuted", reason="log misread")
        return res
    world.scripts["Challenge"] = challenger
    orch = make_orch()
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    ins = orch.get(inv)["insight"]
    assert [h["id"] for h in ins["hypotheses"]] == ["H2"]       # H2 names no support: kept, marked unlinked
    assert "hypothesis:H1" in [u["claim_id"] for u in ins["unsupported"]]


def test_aliasing_llm_makes_prompts_replay_stable():
    seen = []
    inner = MockLLM(lambda m, s: seen.append(m[0]["content"]) or {"narrative": "about <NAME_1>"})
    llm = AliasingLLM(inner)
    out1 = llm.complete([{"role": "user", "content": "Jane is <NAME_ab12cd34>"}], {})
    llm.complete([{"role": "user", "content": "Jane is <NAME_99ff00aa>"}], {})   # another run's salt
    assert seen[0] == seen[1] == "Jane is <NAME_1>"
    assert out1 == {"narrative": "about <NAME_ab12cd34>"}


# ── second /code-review ─────────────────────────────────────────────────────

@pytest.mark.parametrize("coverage", [{"in_scope": 5}, {"accounted": "x", "in_scope": "y"}, {"accounted": None}])
async def test_malformed_coverage_never_halts_the_report(make_orch, world, coverage):
    def odd(env, w):
        res = default_result(env, w)
        res.coverage = coverage
        return res
    world.scripts["TransferLog-K"] = odd
    orch = make_orch()
    inv = await orch.investigate(DEMO4, "analyst")
    assert (await orch.wait(inv)).value == "IN_REVIEW", orch.get(inv)["error"]


def test_superseded_answers_are_not_counted():
    from swarm.orchestrator.consolidator import build_insight
    from swarm.orchestrator.models import ObjectiveSpec
    spec = ObjectiveSpec(objective_type="investigation", entity_ids=[], requested_outputs=["exposure"],
                         time_window={"start": "a", "end": "b", "days": 1})
    old = {"capability": "risk.analyze", "passed": True, "r": 0.9, "superseded": True,
           "coverage": {"accounted": 1, "in_scope": 2}}
    new = {"capability": "risk.analyze", "passed": True, "r": 0.6, "coverage": {"accounted": 2, "in_scope": 2}}
    ins = build_insight(investigation_id="i", objective="o", spec=spec, claims=[], verdicts={}, hypotheses=[],
                        swarm=[], plan_gaps=[], node_gaps=[], outcomes=[old, new], decision_hash="h")
    assert ins.confidence == 0.6 and ins.gaps == []


def _late_vendor_ref(world):
    def contract_without_ref(env, w):
        res = default_result(env, w)
        res.artifacts.pop("vendor_ref")
        return res

    async def transfers_with_ref(env, w):
        await asyncio.sleep(0.05)
        res = default_result(env, w)
        res.artifacts["vendor_ref"] = [{"vendor_id": "V-12", "name": "PrintNest", "source_evidence": "TR-9"}]
        return res
    world.scripts.update({"ContractReader": contract_without_ref, "TransferLog-K": transfers_with_ref})


async def test_failed_rerun_keeps_the_earlier_answer(make_orch, world):
    _late_vendor_ref(world)
    orch = make_orch(budget_cost=7)   # 6 paid tasks before Policy re-runs (regulatory has no agent) + FourthParty
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    policy = _node(orch, inv, "policy.check")
    assert policy["state"] == "DONE" and "earlier result kept" in policy["reason"]
    assert "policy.check:1" in orch.swarms[inv].bb.claims                       # findings not erased
    assert not any(o.get("superseded") for o in orch.swarms[inv].outcomes)   # nothing replaced it


async def test_successful_rerun_replaces_and_supersedes_the_earlier_answer(make_orch, world):
    _late_vendor_ref(world)
    orch = make_orch()
    inv = await orch.investigate(DEMO1, "analyst")
    await orch.wait(inv)
    policy = [o for o in orch.swarms[inv].outcomes if o["capability"] == "policy.check"]
    assert [o.get("superseded", False) for o in policy] == [True, False]
    assert len(orch.swarms[inv].bb.get("policy_findings")) == 1               # old answer retracted, not doubled


async def test_halt_starts_no_new_attempts(make_orch, world, audit):
    world.grades[("TransferLog-K", "L1")] = [SLOW]
    orch = make_orch(approval_timeout_s=30)
    inv = await orch.investigate(DEMO4, "analyst")
    await orch.wait_for_request(inv, "upgrade_approval")
    await orch.swarms[inv].halt("operator stop")      # the denied upgrade would otherwise swap to TransferLog-O
    halted_at = next(e.seq for e in audit.of(inv, "swarm_state_changed") if e.payload["to"] == "HALTED")
    assert not [e for e in audit.of(inv, "task_delegated") if e.seq > halted_at]
    assert orch.get(inv)["state"] == "DISSOLVED"
