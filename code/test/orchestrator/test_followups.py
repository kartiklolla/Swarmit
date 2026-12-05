"""Sections 11-12: follow-ups from the team's issues (#3 P4, #5 P1, #13 P1/P2). One test per item.
#11 is tested in test_consolidator.py; all real parts together in test_real_parts.py."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import DEMO1, DEMO3, default_result, grade_of, make_card, open_grant  # noqa: E402
from p2_fakes import audit, gateway, host, make_orch, market, world  # noqa: E402,F401 - fixtures

from swarm.contracts import Denied, Grade, Violation


# ── issue #3 (P4): agents can't write their own grant or read other attempts' evidence ──

async def test_agent_gateway_exposes_only_the_four_agent_calls(make_orch):
    orch = make_orch()
    inv = await orch.investigate(DEMO3, "analyst")
    await orch.wait(inv)
    agw = orch.swarms[inv].agent_gateway
    public = {name for name in dir(agw) if not name.startswith("_")}
    assert public == {"open_grant", "call", "llm", "request_access"}


async def test_open_grant_only_for_the_envelope_and_card_p2_issued(make_orch, world):
    seen = {}

    def script(env, w):
        agw, card = w.handed[env.attempt_id]
        wider = env.model_copy(update={"scope": {**env.scope, "entity_ids": ["V-07", "V-19"]}})
        higher = env.model_copy(update={"level": "L3"})
        other_card = make_card("ExposureCalc")
        for bad_env, bad_card in ((wider, card), (higher, card), (env, other_card)):
            with pytest.raises(Denied):
                agw.open_grant(bad_env, bad_card)
        gid = agw.open_grant(env, card)
        seen["same_again"] = agw.open_grant(env, card) == gid
        seen["gid"], seen["agw"], seen["env"], seen["card"] = gid, agw, env, card
        agw.call(gid, "datashare.count", {})                    # a grant opened here works during the attempt
        return default_result(env, w)

    world.scripts["QuickCount"] = script
    orch = make_orch()
    inv = await orch.investigate(DEMO3, "analyst")
    await orch.wait(inv)
    assert seen["same_again"]
    agw, gid = seen["agw"], seen["gid"]
    # Once the attempt is over, neither its grant nor its envelope can be used again.
    for fn in (lambda: agw.call(gid, "datashare.count", {}), lambda: agw.llm(gid, [], {}),
               lambda: agw.request_access(gid, "customers.lookup", "late"),
               lambda: agw.open_grant(seen["env"], seen["card"])):
        with pytest.raises(Denied):
            fn()


async def test_grant_ids_not_opened_through_the_wrapper_are_refused(make_orch, world):
    errors = []

    def script(env, w):
        agw, _ = w.handed[env.attempt_id]
        open_grant(env, w)
        try:
            agw.call(f"G:{env.attempt_id}-guessed", "datashare.count", {})
        except Denied as e:
            errors.append(str(e))
        return default_result(env, w)

    world.scripts["QuickCount"] = script
    orch = make_orch()
    inv = await orch.investigate(DEMO3, "analyst")
    await orch.wait(inv)
    assert errors == ["grant is not open for a running attempt of this swarm"]


# ── issue #5 (P1) follow-up ─────────────────────────────────────────────────

class ValidatedGrade(Grade):
    """P1's grade() returns a Grade subclass with .violations; its validator can't know the agent."""
    violations: list[Violation] = []


async def test_validator_violations_get_the_attempts_agent_and_attempt_id(make_orch, world, market):
    fake = Violation(kind="fabricated_citation", agent_id="", attempt_id="", detail="EV-404 was never served")
    g = grade_of(1.0)
    world.grades[("QuickCount", "L1")] = [ValidatedGrade(**g.model_dump(), violations=[fake])]
    orch = make_orch()
    inv = await orch.investigate(DEMO3, "analyst")
    await orch.wait(inv)
    listing, _, violations, history = market.failure_calls[0]
    assert listing == ("QuickCount", "L1")
    (v,) = violations
    assert v.kind == "fabricated_citation" and v.agent_id == "QuickCount"
    assert v.attempt_id == history[-1]["attempt_id"] != ""
    assert history[-1]["violations"][0].agent_id == "QuickCount"


def test_p2_tests_have_no_conftest():
    """A conftest under code/ shadows the stdlib `code` module and crashes pdb on a direct folder run (Py 3.13)."""
    assert not (Path(__file__).parent / "conftest.py").exists()


# ── issue #13: a consistency-check rerun (demo 1b) doesn't settle competence ──

async def test_consistency_check_runs_normally_but_is_not_settled(make_orch, market, audit):
    orch = make_orch()
    first = await orch.investigate(DEMO1, "analyst")
    await orch.wait(first)
    await orch.review(first, "approve", by="reviewer", note="ok")
    rerun = await orch.investigate(DEMO1, "analyst", consistency_check=True)
    await orch.wait(rerun)
    await orch.review(rerun, "approve", by="reviewer", note="ok")

    g = orch.get(rerun)
    assert g["state"] == "DISSOLVED" and g["consistency_check"] is True and orch.get(first)["consistency_check"] is False
    assert g["decision_hash"] == orch.get(first)["decision_hash"]
    assert [inv for inv, _ in market.settled] == [first]                 # settle() never called for the rerun
    (dissolved,) = audit.of(rerun, "swarm_dissolved")
    assert dissolved.payload["score_changes"] == [] and dissolved.payload["settlement"] == "skipped: consistency check"
    assert audit.of(rerun, "investigation_created")[0].payload["consistency_check"] is True
    assert audit.of(first, "swarm_dissolved")[0].payload["settlement"] == "settled"
