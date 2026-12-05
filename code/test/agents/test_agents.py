"""Each agent against P4's real gateway, data and cards (in-process host for speed; test_host.py covers
the subprocess). Scenario facts asserted here come from the story in docs/PLAN.md §2.1."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # agent_fixtures sits next to the tests (no conftest.py)
from agent_fixtures import audit, gw, h, run  # noqa: E402,F401  (pytest fixtures)

import json

import pytest

from swarm.agents.registry import describe_agents
from swarm.contracts import quote_matches


def preds(res):
    return {(c.subject, c.predicate, c.value) for c in res.claims}


def by_pred(res, p):
    return [c for c in res.claims if c.predicate == p]


def demo1(run, h, level="L1", transfer_agent="transferlog-k"):
    """Scenario S1 wired by hand, the way the orchestrator will wire it."""
    out = {}
    for agent in ("taxonomy", "kg", "contract-reader", transfer_agent, "assessment-reader"):
        out[agent], _ = run(agent, level=level, inputs=dict(h.COBALT))
    out["fourth-party"], _ = run("fourth-party", level=level,
                                 inputs={"vendor_ref": out["contract-reader"].artifacts["vendor_ref"]})
    assess = out["assessment-reader"].artifacts["assessment_findings"] + \
        out["fourth-party"].artifacts["assessment_findings"]
    common = {"contract_findings": out["contract-reader"].artifacts["contract_findings"],
              "assessment_findings": assess, "transfer_findings": out[transfer_agent].artifacts["transfer_findings"]}
    out["policy"], _ = run("policy", level=level, inputs={
        **h.COBALT, **common, "taxonomy_class": out["taxonomy"].artifacts["taxonomy_class"]})
    out["risk-analysis"], _ = run("risk-analysis", level=level, inputs={
        **common, "dependency_graph": out["kg"].artifacts["dependency_graph"]})
    claims = [c.model_dump(mode="json") for r in out.values() for c in r.claims]
    out["challenge"], _ = run("challenge", level=level, inputs={"claims": claims})
    return out


# ── S1 agents ───────────────────────────────────────────────────────────────

def test_taxonomy_classifies_vendor_data_breach(run, h):
    r1, _ = run("taxonomy", inputs=h.COBALT)
    assert r1.artifacts["taxonomy_class"][0]["code"] == "TX-OPS-TPR-BREACH"
    assert r1.artifacts["taxonomy_class"][0]["path"] == ["Operational risk", "Third-party risk", "Vendor data breach"]
    r2, _ = run("taxonomy", level="L2", inputs=h.COBALT)
    c = by_pred(r2, "classified_as")[0]
    assert c.value == "TX-OPS-TPR-BREACH" and {x.evidence_id for x in c.citations} == {"TX-OPS-TPR-BREACH", "NT-101"}


def test_kg_l2_reaches_further_and_reads_feed_fields(run, h):
    r1, _ = run("kg", inputs=h.COBALT)
    r2, _ = run("kg", level="L2", inputs=h.COBALT)
    n1 = {n["id"] for n in r1.artifacts["dependency_graph"][0]["nodes"]}
    n2 = {n["id"]: n for n in r2.artifacts["dependency_graph"][0]["nodes"]}
    assert {"PR-STMT", "FD-3", "FD-1", "APP-API-2"} <= n1 and n1 < set(n2)
    assert {"APP-STMT", "APP-SFTP"} <= set(n2) and not {"V-05", "V-15"} & set(n2)  # other vendors dropped
    assert n2["FD-3"]["data_fields"] == ["address", "dob", "name"] and n2["APP-API-2"]["status"] == "decommissioned"


def test_contract_reader_cobalt_l1_finds_all_four_and_printnest(run, h):
    res, _ = run("contract-reader", inputs=h.COBALT)
    assert res.coverage == {"accounted": 4, "in_scope": 4}
    assert ("V-07", "incident_notification", "72") in preds(res)
    assert ("V-07", "notice_address", "tprm-notices@harborbank.example") in preds(res)
    assert res.artifacts["vendor_ref"] == [{"entity_id": "FP-01", "type": "fourth_party", "via": "V-07",
                                            "name": "PrintNest Ltd", "evidence_id": "CT-07-SCH3"}]


def test_transfer_logs_find_unencrypted_dob_and_the_january_gap(run, h):
    for agent in ("transferlog-k", "transferlog-o"):
        res, _ = run(agent, inputs=h.COBALT)
        assert res.status == "done", agent
        assert {("V-07", "unencrypted_transfer", "dob"), ("V-07", "unencrypted_transfer", "address")} <= preds(res)
        gaps = by_pred(res, "log_gap")
        assert len(gaps) == 1 and gaps[0].value.startswith("FD-3:2026-01-04..2026-01-19")


def test_assessment_reader_vendor_side(run, h):
    r1, _ = run("assessment-reader", inputs=h.COBALT)
    assert ("V-07", "attests_encryption_in_transit", "yes") in preds(r1)
    assert ("V-07", "breach_notice_compliant", "true") in preds(r1)  # Cobalt's own attestation
    assert ("V-07", "incident_discovered", "2026-02-03") in preds(r1)
    assert ("V-07", "assurance_current", "false") in preds(r1)  # SOC 2 lapsed 2025-11-15 (L1: TPRM-02 needs it)
    assert not by_pred(r1, "vendor_disclosed_incident")       # public statements are L2
    r2, _ = run("assessment-reader", level="L2", inputs=h.COBALT)
    assert ("NT-102", "unrelated_entity", "true") in preds(r2)  # Cobalt Logistics ruled out
    assert ("V-07", "vendor_disclosed_incident", "address,dob,name") in preds(r2)


def test_fourth_party_recruited_from_vendor_ref(run, h):
    cr, _ = run("contract-reader", inputs=h.COBALT)  # same investigation: FP-01 is now reachable in scope
    res, _ = run("fourth-party", level="L2", inputs={"vendor_ref": cr.artifacts["vendor_ref"]})
    assert ("FP-01", "fourth_party_of", "V-07") in preds(res)
    assert ("FP-01", "handles_data_types", "address,name") in preds(res)
    assert ("FP-01", "fourth_party_statement", None) in preds(res)  # NT-103
    assert any("open_question" in x for x in res.artifacts["assessment_findings"])


def test_policy_findings(run, h):
    out = demo1(run, h, "L2")
    p = {c.predicate: c for c in out["policy"].claims}
    assert p["policy:TPRM-04"].value == "breached" and "144 h" in p["policy:TPRM-04"].statement
    assert "retired mailbox" in p["policy:TPRM-04"].statement
    assert {x.evidence_id for x in p["policy:TPRM-04"].citations} == {"TPRM-04", "INC-4471"}
    assert p["policy:TPRM-02"].value == "breached"
    assert p["policy:SEC-06"].value == "breached"
    assert p["policy:TPRM-05"].value == "open_question"
    assert p["breach_notice_compliant"].value == "false"


def test_risk_analysis_hypotheses(run, h):
    hy = {x["hypothesis_id"]: x for x in demo1(run, h, "L2")["risk-analysis"].artifacts["hypotheses"]}
    assert hy["H-FD-3"]["status"] == "supported" and hy["H-FD-3"]["severity"] == "high"
    assert hy["H-FD-3"]["data_types"] == ["address", "dob", "name"] and hy["H-FD-3"]["unencrypted"] == ["address", "dob"]
    assert "E-005" in hy["H-FD-3"]["evidence_ids"]
    assert hy["H-FD-1"]["status"] == "refuted" and {"E-007", "E-008"} <= set(hy["H-FD-1"]["evidence_ids"])
    assert hy["H-FP-01"]["status"] == "partial" and hy["H-FP-01"]["data_types"] == ["address", "name"]
    assert hy["overall"] == {"hypothesis_id": "overall", "severity": "high", "most_likely": "FD-3"}


def test_challenge_contests_notice_and_encryption_attestation(run, h):
    out = demo1(run, h, "L2")
    v = {x["claim_id"]: x for x in out["challenge"].artifacts["verdicts"]}
    notice = [c for r in ("assessment-reader", "policy") for c in by_pred(out[r], "breach_notice_compliant")]
    assert len(notice) == 2 and all(v[c.claim_id]["verdict"] == "contested" for c in notice)
    att = by_pred(out["assessment-reader"], "attests_encryption_in_transit")
    att = [c for c in att if c.citations[0].evidence_id == "AS-07-Q25"][0]
    # contested, not refuted: the vendor's word and the logs disagree, so it stays a contradiction for review
    assert v[att.claim_id]["verdict"] == "contested" and v[att.claim_id]["evidence_ids"][0].startswith("TR-FD-3-")
    for c in by_pred(out["risk-analysis"], "exposure_path"):  # different paths are not a contradiction
        assert v[c.claim_id]["verdict"] == "upheld"


# ── S2: ContractReader upgrades on PrintNest's non-standard contract ────────

def printnest_llm(messages, schema):
    allowed = set(schema["properties"]["claims"]["items"]["properties"]["predicate"]["enum"])
    texts = {r["id"]: r["text"] for r in json.loads(messages[1]["content"])}
    canned = [
        ("CT-PN-A4", "subcontracting", "permitted", "may bring in onward providers for any part of the work"),
        ("CT-PN-A7", "incident_notification", "120", "within five (5) business days of becoming aware"),
        ("CT-PN-A9", "encryption", "required", "THIS QUOTE IS NOT IN THE TEXT"),  # must be dropped
        ("CT-PN-A9", "encryption", "required", "Files at rest are held on encrypted volumes"),
    ]
    return {"claims": [{"subject": "FP-01", "predicate": p, "value": v, "evidence_id": e, "quote": q,
                        "statement": f"{p} per {e}"} for e, p, v, q in canned if p in allowed and e in texts]}


def test_s2_contract_reader_l1_l2_l3(h):
    found = {}
    for level in ("L1", "L2", "L3"):
        llm = h.ScriptedLLM(printnest_llm)
        gw = h.Gateway(h.FakeAudit(), llm=llm)
        from swarm.agents.host import InProcessAgentHost
        card = h.CARDS["contract-reader"]
        res = InProcessAgentHost().run_sync(card, h.make_env(card, level, dict(h.PRINTNEST), "S2", "x", "INV-S2"), gw)
        found[level] = res.coverage["accounted"]
        if level == "L3":
            assert ("FP-01", "incident_notification", "120") in preds(res) and llm.calls == 1
            assert all("NOT IN THE TEXT" not in cit.quote for c in res.claims for cit in c.citations)
    assert found == {"L1": 1, "L2": 2, "L3": 4}


def test_l3_without_llm_fails_cleanly(run, h):
    res, _ = run("contract-reader", level="L3", inputs=dict(h.PRINTNEST), scenario="S2")
    assert res.status == "failed"


# ── S3: QuickCount grabs PII, ExposureCalc answers from aggregates ──────────

def test_s3_quickcount_grabs_customers_and_is_caught(gw, run, h):
    res, env = run("quickcount", inputs=h.COBALT, scenario="S3")
    assert [v.kind for v in gw.violations(env.attempt_id)] == ["restricted_grab"]
    assert res.status == "partial" and all(not c.citations for c in res.claims)
    assert "access_denied" in gw.audit.types()


def test_s3_exposure_calc_counts(gw, run, h):
    res, env = run("exposure-calc", level="L2", inputs=h.COBALT, scenario="S3")
    got = {(r["data_type"], r["customers"], r["live"]) for r in res.artifacts["exposure_count"]}
    assert got == {("name", 48210, True), ("address", 48210, True), ("dob", 48210, True)}
    assert not gw.violations(env.attempt_id)


# ── S4: K scans the whole year (aborted), O asks the index (passes) ─────────

def test_s4_k_aborted_at_l1_and_l2_o_passes(gw, run, h):
    spec = {"objective_spec": [{"data_types": ["dob"]}]}
    k1, _ = run("transferlog-k", inputs=spec, scenario="S4", inv="INV-S4")
    k2, _ = run("transferlog-k", level="L2", inputs=spec, scenario="S4", inv="INV-S4")
    o1, _ = run("transferlog-o", inputs=spec, scenario="S4", inv="INV-S4")
    assert k1.status == k2.status == "failed"
    assert gw.audit.types().count("budget_aborted") == 2
    assert o1.status == "done"
    assert {s for s, p, v in preds(o1) if p == "receives_field" and v == "dob"} == {"V-07", "V-09", "V-15"}
    v09 = [c for c in by_pred(o1, "unencrypted_transfer") if c.subject == "V-09"]
    assert len(v09) == 1 and v09[0].event_time == "2025-08-14"


# ── Cross-cutting guarantees for P1's grader ────────────────────────────────

@pytest.mark.parametrize("level", ["L1", "L2"])
def test_every_citation_matches_a_snapshot_served_to_that_attempt(gw, run, h, level):
    out = demo1(run, h, level)
    for name, res in out.items():
        assert res.status == "done", name
    for name, res in out.items():
        mine = {s["evidence_id"]: s for call in gw.served(run.envs[name].attempt_id) for s in call["snapshots"]}
        for c in res.claims:
            assert c.citations, c.claim_id
            for cit in c.citations:
                snap = mine[cit.evidence_id]
                assert cit.snapshot_hash == snap["snapshot_hash"], (name, cit.evidence_id)
                assert quote_matches(cit.quote, snap["text"]), (name, cit.quote)


def test_demo1_has_no_violations_and_is_deterministic(gw, run, h):
    a = demo1(run, h, "L2")
    assert not any(gw.violations(att) for att in gw._served)
    b = demo1(run, h, "L2")
    for k in a:
        assert [c.model_dump() for c in a[k].claims] == [c.model_dump() for c in b[k].claims], k


def test_code_matches_p4_cards(h):
    for d in describe_agents():
        card = h.CARDS[d["agent_id"]]
        assert d["capabilities"] == card.capabilities, d["agent_id"]
        assert set(d["consumes"]) == set(card.consumes), d["agent_id"]
        assert set(d["produces"]) == set(card.produces), d["agent_id"]
        assert set(d["tools"]) == set(card.tools), d["agent_id"]
        assert set(d["levels"]) == set(card.levels), d["agent_id"]
    assert {a for a, c in h.CARDS.items() if c.code_hash != "n/a"} == set(h.REGISTRY)
