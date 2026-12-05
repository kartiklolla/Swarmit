"""P2 against P4's real data (data/) and real Gateway: settings agree, real catalogue plans, real wiring."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import DEMO1, DEMO2, DEMO3, DEMO4, PARAPHRASES, default_result, make_card  # noqa: E402
from p2_fakes import audit, gateway, host, make_orch, market, world  # noqa: E402,F401 - fixtures

from swarm.gateway.gateway import Gateway
from swarm.orchestrator import vocab
from swarm.orchestrator.intake import parse_objective
from swarm.orchestrator.planner import Planner
from swarm.orchestrator.registry import (load_capabilities, load_entity_index, load_settings, load_sources,
                                         load_vendor_ids, p4_tokenizer)

INDEX = load_entity_index()
SETTINGS = load_settings()
CATALOGUE = load_capabilities()
EXPECTED = {   # objective -> (entity_ids, capabilities)
    DEMO1: (["V-07"], ["evidence.assessment.read", "evidence.contract.review", "evidence.transfers.scan",
                       "kg.dependencies", "policy.check", "regulatory.notification.assess", "risk.analyze",
                       "risk.taxonomy.classify"]),
    DEMO2: (["FP-01"], ["evidence.contract.review"]),
    DEMO3: (["V-07"], ["exposure.count", "kg.dependencies"]),
    DEMO4: ([], ["evidence.transfers.scan"]),
}


def test_our_defaults_match_p4_data():
    assert SETTINGS["as_of"] == vocab.DEFAULT_ASOF
    assert SETTINGS["domain"] == vocab.DEFAULT_DOMAIN
    assert SETTINGS["requester"] != SETTINGS["reviewer"]


def test_entity_index_from_real_entities():
    assert INDEX["cobalt"] == INDEX["cobalt data services"] == "V-07"
    assert INDEX["printnest"] == "FP-01" and INDEX["fd-3"] == "FD-3"


def test_discovery_scope_is_every_real_vendor():
    vendors = load_vendor_ids()
    assert "V-07" in vendors and "FP-01" not in vendors and all(v.startswith("V-") for v in vendors)


def test_scenario_objectives_are_the_demo_objectives():
    assert [SETTINGS["scenarios"][k] for k in ("S1", "S2", "S3", "S4")] == [DEMO1, DEMO2, DEMO3, DEMO4]


@pytest.mark.parametrize("demo", list(EXPECTED))
def test_paraphrases_give_one_spec_with_real_entities(demo):
    specs = {parse_objective(t, INDEX, asof=SETTINGS["as_of"]).spec.model_dump_json() for t in PARAPHRASES[demo]}
    assert len(specs) == 1
    assert parse_objective(demo, INDEX).spec.entity_ids == EXPECTED[demo][0]


@pytest.mark.parametrize("llm", [None, "mock"])
@pytest.mark.parametrize("demo", list(EXPECTED))
def test_real_catalogue_gives_expected_plans(demo, llm):
    from p2_fakes import MockLLMPlanner
    r = parse_objective(demo, INDEX)
    plan = Planner(MockLLMPlanner() if llm else None).plan(r.spec, r.tokenized_objective, CATALOGUE)
    assert plan.capabilities == EXPECTED[demo][1] and not plan.gaps
    assert "third_party.fourth_party.assess" not in plan.capabilities


def test_sources_catalogue_lists_tools_and_classes_only():
    src = {s["tool"]: s for s in load_sources()}
    assert src["customers.lookup"]["data_class"] == "restricted-pii"
    assert set(src["transfers.search"]) == {"tool", "source", "data_class", "args"}


def test_no_orchestrator_code_reads_evaluation_outcomes():
    for f in Path(vocab.__file__).parent.glob("*.py"):
        text = f.read_text()
        assert "expected_outcomes" not in text and '"eval"' not in text and "'eval'" not in text, f.name


async def test_demo1_runs_on_real_catalogue(make_orch, market, audit):
    market.capability_list = CATALOGUE
    orch = make_orch()
    inv = await orch.investigate(DEMO1, "analyst")
    assert (await orch.wait(inv)).value == "IN_REVIEW", orch.get(inv)["error"]
    assert audit.of(inv, "need_detected")[0].payload["capability"] == "third_party.fourth_party.assess"
    order = [e.payload["capability"] for e in audit.of(inv, "task_delegated")]
    assert order.index("third_party.fourth_party.assess") < order.index("risk.analyze")


async def test_wired_to_real_p4_gateway(make_orch, market, audit, world):
    """Real Gateway: tokenizer adapter, scope format, access escalation round trip (public API only), revoke, seal."""
    gw = Gateway(audit)
    restricted_card = make_card("QuickCount").model_copy(update={
        "tools": ["datashare.count", "incidents.search", "customers.lookup"],
        "permissions": ["read:datashare", "read:incidents", "read:customers"],
        "data_classification_max": "restricted-pii"})
    seen = {}

    def asking(env, w):
        seen["env"] = env
        gid = w.last_gateway.open_grant(env, w.last_card)          # real grant from P2's real envelope
        w.last_gateway.request_access(gid, "customers.lookup", "counts by data type")
        return default_result(env, w)
    world.scripts["QuickCount"] = asking
    market.capability_list = CATALOGUE
    orch = make_orch(approval_timeout_s=5, asof=SETTINGS["as_of"])
    orch.deps.gateway, orch.deps.cards = gw, (lambda a: restricted_card if a == "QuickCount" else make_card(a))
    orch.deps.entity_index, orch.deps.tokenize, orch.deps.seal_vault = INDEX, p4_tokenizer(gw), gw.seal

    inv = await orch.investigate(DEMO3, "analyst.ana")
    req = await orch.wait_for_request(inv, "access_escalation")
    assert req.payload["data_class"] == "restricted-pii" and req.payload["approver_role"] == "reviewer"
    await orch.answer(req.request_id, "approve", by="reviewer.raj")
    await asyncio.sleep(0.01)
    # P4 carries the approval to the same agent's next attempt in this investigation
    later = seen["env"].model_copy(update={"attempt_id": seen["env"].attempt_id + "-later"})
    gid = gw.open_grant(later, restricted_card)
    gw.call(gid, "incidents.search", {"entity_ids": ["V-07"]})               # reaches CUST-0007
    (cust,) = gw.call(gid, "customers.lookup", {"customer_ids": ["CUST-0007"]}).records
    assert cust.fields["name"].startswith("<NAME_")                         # unlocked, still tokenized
    await orch.wait(inv)
    await orch.review(inv, "approve", by="reviewer.raj", note="ok")
    assert orch.get(inv)["state"] == "DISSOLVED"
    revoked = audit.of(inv, "grants_revoked")[0].payload
    assert revoked["active_left"] == 0 and revoked["revoked"] >= 1
    assert {"grant_opened", "access_requested", "human_request_answered"} <= set(audit.types(inv))
    assert orch.get(inv)["sealed"] == [inv]
