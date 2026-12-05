import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import CAPABILITIES, DEMO1, DEMO2, DEMO3, DEMO4, ENTITY_INDEX, PARAPHRASES, planner_responder  # noqa: E402

from swarm.orchestrator.intake import parse_objective
from swarm.orchestrator.llm import MockLLM, NoLLM
from swarm.orchestrator.planner import Planner

DEMO1_CAPS = ["evidence.assessment.read", "evidence.contract.review", "evidence.transfers.scan", "kg.dependencies",
              "policy.check", "regulatory.notification.assess", "risk.analyze", "risk.taxonomy.classify"]
EXPECTED = {
    DEMO1: DEMO1_CAPS,
    DEMO2: ["evidence.contract.review"],
    DEMO3: ["exposure.count", "kg.dependencies"],
    DEMO4: ["evidence.transfers.scan"],
}


def _plan(planner, text, catalogue=CAPABILITIES):
    r = parse_objective(text, ENTITY_INDEX)
    return planner.plan(r.spec, r.tokenized_objective, catalogue)


@pytest.mark.parametrize("demo", list(EXPECTED))
def test_demo_plans_have_expected_capabilities(demo):
    plan = _plan(Planner(MockLLM(planner_responder)), demo)
    assert plan.capabilities == EXPECTED[demo]
    assert plan.source == "llm"
    assert plan.nodes[-1].capability == "evidence.challenge" and plan.nodes[-1].origin == "post_stage"


def test_invented_ids_dropped_and_post_stage_not_planned_twice():
    plan = _plan(Planner(MockLLM(planner_responder)), DEMO1)
    assert plan.rejected_ids == ["made.up.capability"]
    assert "evidence.challenge" not in plan.capabilities
    assert [n.capability for n in plan.nodes].count("evidence.challenge") == 1


def test_fourth_party_is_not_planned_up_front():
    plan = _plan(Planner(MockLLM(planner_responder)), DEMO1)
    assert "third_party.fourth_party.assess" not in plan.capabilities   # only recruited at runtime


def test_backward_chaining_adds_prerequisites():
    # LLM proposes only exposure.count; chaining must add its dependency_graph producer
    plan = _plan(Planner(MockLLM({"capabilities": ["exposure.count"]})), DEMO3)
    origins = {n.capability: n.origin for n in plan.nodes}
    assert origins["exposure.count"] == "proposed" and origins["kg.dependencies"] == "prerequisite"


def test_done_unknown_need_becomes_gap():
    catalogue = [c for c in CAPABILITIES if c.id != "regulatory.notification.assess"]
    plan = _plan(Planner(MockLLM(planner_responder)), DEMO1, catalogue)
    assert plan.gaps == [{"type": "notification_view", "needed_by": "goal",
                          "reason": "no capability produces notification_view"}]
    assert "regulatory.notification.assess" not in plan.capabilities   # no "closest match"


def test_done_same_objective_twice_gives_same_plan_and_one_llm_call():
    llm = MockLLM(planner_responder)
    planner = Planner(llm)
    first, second = _plan(planner, DEMO1), _plan(planner, DEMO1)
    assert (first.source, second.source) == ("llm", "cache")
    assert first.model_dump(exclude={"source"}) == second.model_dump(exclude={"source"})
    assert len(llm.calls) == 1


@pytest.mark.parametrize("demo", list(EXPECTED))
def test_done_paraphrases_give_same_capability_set(demo):
    llm = MockLLM(planner_responder)
    planner = Planner(llm)
    plans = [_plan(planner, text) for text in PARAPHRASES[demo]]
    assert {tuple(p.capabilities) for p in plans} == {tuple(EXPECTED[demo])}
    assert len(llm.calls) == 1            # every rewording after the first hits the plan cache


@pytest.mark.parametrize("llm", [None, NoLLM()])
@pytest.mark.parametrize("demo", list(EXPECTED))
def test_no_llm_falls_back_to_the_same_plan(llm, demo):
    plan = _plan(Planner(llm), demo)
    assert plan.source == "fallback" and plan.capabilities == EXPECTED[demo]


def test_catalogue_change_invalidates_cache():
    llm = MockLLM(planner_responder)
    planner = Planner(llm)
    _plan(planner, DEMO2)
    _plan(planner, DEMO2, CAPABILITIES[:-1])
    assert len(llm.calls) == 2


def test_any_llm_error_falls_back_instead_of_raising():
    def broken(messages, schema):
        raise TypeError("the JSON object must be str, not NoneType")
    plan = _plan(Planner(MockLLM(broken)), DEMO2)
    assert plan.source == "fallback" and plan.capabilities == EXPECTED[DEMO2]


def test_fallback_from_an_outage_is_not_cached():
    from swarm.orchestrator.llm import LLMUnavailable
    calls = {"n": 0}

    def flaky(messages, schema):
        calls["n"] += 1
        if calls["n"] == 1:
            raise LLMUnavailable("timeout")
        return planner_responder(messages, schema)
    planner = Planner(MockLLM(flaky))
    assert _plan(planner, DEMO1).source == "fallback"
    assert _plan(planner, DEMO1).source == "llm"        # provider back: asked again, not served the fallback
    assert _plan(planner, DEMO1).source == "cache"


def test_fallback_is_cached_when_no_llm_is_configured():
    planner = Planner(None)
    assert [_plan(planner, DEMO2).source for _ in range(2)] == ["fallback", "cache"]
