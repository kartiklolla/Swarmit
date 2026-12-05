"""Section 12: P2 driving all four real parts, wired as in registry.py's docstring, with no LLM.

P1's MarketplaceService + AuditLedger, P3's agents (InProcessAgentHost: same agents as the subprocess host, without
the process isolation, so the test stays fast), P4's Gateway and data. This catches contract drift between the
parts (P1's suggestion on issue #5) and checks issues #11 and #13 against real agent output.
"""
import asyncio

import pytest

from swarm.agents import InProcessAgentHost
from swarm.gateway.gateway import Gateway
from swarm.marketplace import AuditLedger, MarketplaceService, Registry
from swarm.orchestrator import Orchestrator, OrchestratorConfig, OrchestratorDeps
from swarm.orchestrator import consolidator, vocab
from swarm.orchestrator.models import SwarmState as S
from swarm.orchestrator.registry import (DATA, load_entity_index, load_settings, load_sources, load_vendor_ids,
                                         p4_tokenizer)

SETTINGS = load_settings()
DEMOS = SETTINGS["scenarios"]
REVIEWER = "reviewer.raj"


def wire() -> tuple[Orchestrator, MarketplaceService, AuditLedger]:
    ledger = AuditLedger()
    market = MarketplaceService(Registry.from_registry_dir(DATA / "registry"), ledger)
    gw = Gateway(ledger)
    deps = OrchestratorDeps(marketplace=market, audit=ledger, host=InProcessAgentHost(), gateway=gw,
                            cards=market.card, checkpoint=ledger.checkpoint, entity_index=load_entity_index(),
                            sources=load_sources(), discovery_entities=load_vendor_ids(),
                            tokenize=p4_tokenizer(gw), seal_vault=gw.seal)
    config = OrchestratorConfig(asof=SETTINGS["as_of"], domain=SETTINGS["domain"], approval_timeout_s=5)
    return Orchestrator(deps, config), market, ledger


async def drive(orch: Orchestrator, objective: str, **kw) -> str:
    """Run one demo the way the presenter does: approve every upgrade/access card, then approve the review."""
    inv = await orch.investigate(objective, "analyst.ana", **kw)
    loop = asyncio.get_running_loop()
    end = loop.time() + 30
    while loop.time() < end:
        sw = orch.swarms[inv]
        pending = [r for r in sw.open_requests.values() if r.kind != "final_review"]
        if sw.state in (S.IN_REVIEW, S.DISSOLVED, S.HALTED) and not pending:
            break
        for r in pending:
            await orch.answer(r.request_id, "approve", REVIEWER)
        await asyncio.sleep(0.01)
    assert orch.get(inv)["state"] == "IN_REVIEW", orch.get(inv)["error"]
    await orch.review(inv, "approve", by=REVIEWER, note="ok")
    return inv


def score_changes(ledger: AuditLedger, inv: str) -> dict[tuple[str, str], tuple[int, int]]:
    (ev,) = ledger.events(inv, "swarm_dissolved")
    return {tuple(c["listing"]): (c["before"], c["after"]) for c in ev.payload["score_changes"]}


async def test_demo1_on_real_parts_has_exactly_the_two_real_contradictions():
    """Issue #11's check: the notice conflict and the encryption contradiction, nothing else; confidence 0.95²."""
    orch, _, ledger = wire()
    inv = await drive(orch, DEMOS["S1"])
    g = orch.get(inv)
    assert g["state"] == "DISSOLVED" and g["audit_verified"] is True
    ins = g["insight"]
    assert sorted((k["subject"], k["predicate"]) for k in ins["contradictions"]) == [
        ("V-07", "attests_encryption_in_transit vs unencrypted_transfer"), ("V-07", "breach_notice_compliant")]
    enc = next(k for k in ins["contradictions"] if k["predicate"].startswith("attests_encryption"))
    assert {s["agent_id"] for s in enc["sides"]} == {"assessment-reader", "transferlog-k"}
    assert ins["confidence_formula"].endswith("0.95^contradictions")
    assert len(ledger.events(inv, "contradiction_found")) == 2


async def test_demo_script_in_order_matches_plan_5_3_when_1b_is_a_consistency_check():
    """Issue #13 (option 1): demo 1b doesn't settle competence, so demos 2 and 4 show PLAN §5.3's numbers."""
    orch, market, ledger = wire()
    inv1 = await drive(orch, DEMOS["S1"])
    inv1b = await drive(orch, DEMOS["S1B"], consistency_check=True)
    assert orch.get(inv1)["decision_hash"] == orch.get(inv1b)["decision_hash"]          # 1b: same swarm, same hash
    (dissolved_1b,) = ledger.events(inv1b, "swarm_dissolved")
    assert dissolved_1b.payload["score_changes"] == [] and dissolved_1b.payload["settlement"].startswith("skipped")
    assert not ledger.events(inv1b, "score_changed")

    d2 = score_changes(ledger, await drive(orch, DEMOS["S2"]))
    assert d2[("contract-reader", "L1")] == (86, 68)
    assert d2[("contract-reader", "L2")] == (80, 71)
    # contract-reader L3 needs an LLM; with none wired it fails (issue #10, P4 is wiring it), so not checked here

    await drive(orch, DEMOS["S3"])
    assert market.score(("quickcount", "L1"), "exposure.count") == 19 and market.is_quarantined("quickcount")

    d4 = score_changes(ledger, await drive(orch, DEMOS["S4"]))
    assert d4[("transferlog-k", "L1")] == (93, 65)
    assert d4[("transferlog-k", "L2")] == (92, 64)
    assert d4[("transferlog-o", "L1")] == (85, 90)


async def test_p2_and_p3_contradiction_rules_agree():
    """#11 asks P2 and P3 to agree. P3's Challenge uses swarm.agents.vocab; the consolidator keeps its own copy (no
    runtime import of another part's code), and this test keeps the two identical."""
    from swarm.agents.vocab import OPPOSING, find_contradictions as p3_rule
    assert {(a, b) for a, _, b in OPPOSING} == set(vocab.OPPOSING_PREDICATES.items())
    assert all(answer == "true" for _, answer, _ in OPPOSING)
    orch, _, _ = wire()
    findings = orch.get(await drive(orch, DEMOS["S1"]))["insight"]["findings"]

    def c(cid, subject, predicate, value, polarity="supports"):
        return {"claim_id": cid, "agent_id": "a", "capability": "c", "statement": "s", "subject": subject,
                "predicate": predicate, "value": value, "polarity": polarity}
    mixed = [c("1", "V-07", "exposure_path", "FD-3"), c("2", "V-07", "exposure_path", "FD-3", "refutes"),
             c("3", "V-07", "breach_notice_compliant", None), c("4", "V-07", "breach_notice_compliant", "no"),
             c("5", "V-19", "attests_encryption_in_transit", "Yes"), c("6", "V-19", "unencrypted_transfer", "dob"),
             c("7", "V-07", "attests_encryption_in_transit", "no"), c("8", "V-07", "unencrypted_transfer", "dob")]
    for claims in (findings, mixed):
        assert consolidator.find_contradictions(claims) == p3_rule(claims)


@pytest.mark.parametrize("demo", ["S1", "S3", "S4"])
async def test_each_demo_dissolves_with_a_verified_audit_chain(demo):
    orch, _, _ = wire()
    g = orch.get(await drive(orch, DEMOS[demo]))
    assert g["state"] == "DISSOLVED" and g["audit_verified"] is True and g["error"] is None
