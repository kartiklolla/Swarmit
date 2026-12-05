"""Regression tests for the independent code review of P3 (one test per finding), plus orchestrator-shaped inputs.

Most use a stub tool client with a few hand-written records, so the exact situation the reviewer described
can be reproduced even where the Harbor Bank data does not contain it."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # agent_fixtures sits next to the tests (no conftest.py)
from agent_fixtures import audit, gw, h, run  # noqa: E402,F401  (pytest fixtures)

import asyncio
import shutil
import time
from datetime import date
from pathlib import Path

import pytest

from swarm.agents import registry as R
from swarm.agents.assessment_reader import AssessmentReaderAgent, add_months
from swarm.agents.base import find_dates
from swarm.agents.challenge import ChallengeAgent
from swarm.agents.contract_reader import ContractReaderAgent, notice_hours
from swarm.agents.fourth_party import FourthPartyAgent
from swarm.agents.host import AgentCrashed, AgentKilled, InProcessAgentHost, SubprocessAgentHost
from swarm.agents.kg import KGAgent
from swarm.agents.policy import PolicyAgent
from swarm.agents.registry import REGISTRY
from swarm.agents.risk_analysis import RiskAnalysisAgent
from swarm.agents.testing import TEST_REGISTRY
from swarm.contracts import Citation, EvidenceRecord, TaskEnvelope, ToolResult

WINDOW = ["2025-11-14", "2026-02-11"]


def rec(id, text, entity_ids=(), ts=None, source="x", **fields):
    return EvidenceRecord(id=id, source=source, ts=ts, entity_ids=list(entity_ids), text=text,
                          classification="internal", fields=fields)


class Stub:
    """Tool client returning fixed records per tool (no gateway)."""

    def __init__(self, **by_tool):
        self.by_tool = {k.replace("_", "."): v for k, v in by_tool.items()}

    def call(self, tool, args):
        recs = self.by_tool.get(tool, [])
        return ToolResult(records=recs, total_in_scope=len(recs), simulated_ms=1)

    def llm(self, messages, schema):
        raise RuntimeError("no llm")

    def request_access(self, resource, reason):
        raise RuntimeError("no")


def run_agent(cls, client, level="L2", inputs=None, objective="x", entity_ids=("V-07",)):
    env = TaskEnvelope(task_id="T", attempt_id="A", investigation_id="I", capability=cls.capability, level=level,
                       objective=objective, inputs=inputs or {}, allowed_tools=list(cls.tools),
                       scope={"entity_ids": list(entity_ids), "time_window": WINDOW},
                       output_type=cls.produces[0], budget={"sla_ms": 2000})
    return cls(env, client).execute()


def claim(cid, subject, predicate, value=None, polarity="supports", **extra):
    return {"claim_id": cid, "subject": subject, "predicate": predicate, "value": value, "polarity": polarity,
            "statement": "s", "citations": [Citation(evidence_id="E", snapshot_hash="h", quote="q").model_dump()],
            "derived_from": [], **extra}


def preds(res):
    return {(c.subject, c.predicate, c.value) for c in res.claims}


# ── Finding: ordinary words were read as months ─────────────────────────────

def test_only_real_month_names_are_dates():
    text = "Cobalt runs 5 Marketing feeds and 2 Separate systems; incident on 3 Feb, notified 4 February 2026."
    assert find_dates(text, 2026) == [date(2026, 2, 3), date(2026, 2, 4)]


# ── Finding: claim ids collided, so one finding silently replaced another ───

def test_policy_keeps_one_finding_per_fourth_party():
    tprm05 = rec("TPRM-05", "TPRM-05. Fourth parties that handle Harbor Bank customer data must be assessed by the "
                 "vendor, and the assessment provided to Harbor Bank, before use.")
    up = [claim("fp1", "FP-01", "fourth_party_of", "V-07"), claim("fp2", "FP-02", "fourth_party_of", "V-07"),
          {"subject": "FP-01", "open_question": "none"}, {"subject": "FP-02", "open_question": "none"}]
    res = run_agent(PolicyAgent, Stub(policies_get=[tprm05]), inputs={"assessment_findings": up})
    found = [c for c in res.claims if c.predicate == "policy:TPRM-05"]
    assert len(found) == 2 and {tuple(c.derived_from) for c in found} == {("fp1",), ("fp2",)}


# ── Findings: questionnaire regex grouping, and one answer per topic ────────

def test_free_text_questionnaire_mentioning_subprocessors_is_not_a_no():
    q = rec("Q1", "Vendor questionnaire 2025: all sub-processors are listed in Annex B and assessed annually.",
            ["V-07"])
    res = run_agent(AssessmentReaderAgent, Stub(assessments_get=[q]), level="L1")
    assert ("V-07", "attests_subcontractors", "yes") in preds(res)


def test_free_text_questionnaire_answers_each_topic_separately():
    q = rec("Q2", "Atlas questionnaire 2025: no subcontractors; incident response plan tested annually.", ["V-07"])
    res = run_agent(AssessmentReaderAgent, Stub(assessments_get=[q]), level="L1")
    assert ("V-07", "attests_subcontractors", "no") in preds(res)
    assert ("V-07", "attests_incident_process", "yes") in preds(res)


# ── Finding: discovery date rounded in the vendor's favour ──────────────────

def test_discovery_date_rounds_up_the_notice_window():
    att = rec("ATT", "Cobalt client attestation: Cobalt notified all affected clients of the security incident on "
              "5 February 2026, within 36 hours of discovery.", ["V-07"])
    res = run_agent(AssessmentReaderAgent, Stub(assessments_get=[att]), level="L1")
    assert ("V-07", "incident_discovered", "2026-02-03") in preds(res)  # 36 h can reach back two days


# ── Smaller finding: unreadable dates must not crash an agent ───────────────

def test_invalid_assurance_date_does_not_crash():
    soc = rec("SOC", "SOC 2 Type II report for Cobalt Data Services, issued 2025-13-45, valid until 2026-02-30.",
              ["V-07"])
    res = run_agent(AssessmentReaderAgent, Stub(assessments_get=[soc]))
    assert res.status == "done" and not [c for c in res.claims if c.predicate == "assurance_current"]


# ── Finding: a decommissioned feed that still sent data was 'unconfirmed' ───

def test_decommissioned_feed_still_sending_is_high_risk():
    edge = rec("E-7", "FD-1 to V-07 (status decommissioned).", ["FD-1", "V-07"], src="FD-1", relation="to",
               dst="V-07", status="decommissioned")
    xfer = [claim("t1", "V-07", "receives_field", "dob", feed_id="FD-1")]
    res = run_agent(RiskAnalysisAgent, Stub(graph_neighbors=[edge]), level="L1",
              inputs={"dependency_graph": [{"roots": ["V-07"]}], "transfer_findings": xfer})
    h = {x["hypothesis_id"]: x for x in res.artifacts["hypotheses"]}
    assert h["H-FD-1"]["status"] == "supported" and h["H-FD-1"]["severity"] == "high"
    assert "DECOMMISSIONED but still" in res.claims[0].statement


# ── Finding: Challenge called agreeing claims 'contested' ───────────────────

def test_challenge_normalises_yes_true_and_polarity():
    claims = [claim("a", "V-07", "attests_x", "yes"), claim("b", "V-07", "attests_x", "True"),
              claim("c", "V-09", "ok", "yes"), claim("d", "V-09", "ok", "no", "refutes"),
              claim("e", "V-15", "ok", None, "supports"), claim("f", "V-15", "ok", "false", "refutes")]
    v = {x["claim_id"]: x["verdict"] for x in run_agent(ChallengeAgent, Stub(), level="L1",
                                                   inputs={"claims": claims}).artifacts["verdicts"]}
    assert v["a"] == v["b"] == "upheld"
    assert v["c"] == v["d"] == v["e"] == v["f"] == "contested"


# ── Finding: KG dropped the vendor's own subcontractors at L2 ───────────────

def test_kg_keeps_fourth_party_and_counts_ruled_out_edges():
    edges = [rec("E1", "V-07 subcontracts_to FP-01.", src="V-07", relation="subcontracts_to", dst="FP-01"),
             rec("E2", "CTL-1 covers V-05.", src="CTL-1", relation="covers", dst="V-05"),
             rec("E3", "broken edge", src=None, relation="x", dst="V-07")]
    res = run_agent(KGAgent, Stub(graph_neighbors=edges))
    nodes = {n["id"] for n in res.artifacts["dependency_graph"][0]["nodes"]}
    assert "FP-01" in nodes and "V-05" not in nodes
    assert res.coverage == {"accounted": 3, "in_scope": 3}


# ── Finding: the fourth party could be given the vendor's own name ──────────

def test_subcontractor_name_is_not_the_vendors_own():
    cl = rec("C1", "14. Subcontracting. Cobalt Data Services Ltd may subcontract printing to PrintNest Ltd.",
             ["V-07", "FP-01"], contract_id="CT-07", vendor_id="V-07")
    for inputs in ({}, {"entity_set": [{"entity_id": "V-07", "type": "vendor", "name": "Cobalt Data Services"}]}):
        res = run_agent(ContractReaderAgent, Stub(contracts_get=[cl]), level="L1", inputs=inputs)
        assert res.artifacts["vendor_ref"][0]["name"] == "PrintNest Ltd"


# ── Finding: claim wording was hard-coded, not taken from the cited notice ──

def test_fourth_party_statement_quotes_the_notice():
    ct = rec("CT", "Article 2 - Purpose. PrintNest produces and encloses printed matter.", ["FP-01"],
             contract_id="CT-PN")
    news = rec("N1", "PrintNest Ltd announces a new CEO.", ["FP-01"], ts="2026-01-10")
    res = run_agent(FourthPartyAgent, Stub(contracts_get=[ct], notices_search=[news]),
              inputs={"vendor_ref": [{"entity_id": "FP-01", "via": "V-07", "name": "PrintNest Ltd"}]})
    st = [c for c in res.claims if c.predicate == "fourth_party_statement"][0]
    assert "new CEO" in st.statement and "under review" not in st.statement


def test_routine_vendor_notice_is_not_an_incident_disclosure():
    news = rec("N2", "Cobalt Data Services opens a new print centre.", ["V-07"], ts="2026-01-10")
    named = {"entity_set": [{"entity_id": "V-07", "type": "vendor", "name": "Cobalt Data Services"}]}
    res = run_agent(AssessmentReaderAgent, Stub(notices_search=[news]), inputs=named)
    assert not [c for c in res.claims if c.predicate == "vendor_disclosed_incident"]


# ── Finding: Policy never received the transfer logs from the orchestrator ──

def test_policy_consumes_transfer_findings(h):
    assert "transfer_findings" in PolicyAgent.consumes
    assert "transfer_findings" in h.CARDS["policy"].consumes


# ── Inputs shaped exactly as P2's orchestrator sends them (no names, no data types) ──

ORCH_ENTITIES = {"entity_set": [{"entity_ids": ["V-07"]}]}


def test_orchestrator_shaped_s1_still_finds_notices_and_names(run, h):
    assess, _ = run("assessment-reader", level="L2", inputs=dict(ORCH_ENTITIES))
    assert ("V-07", "vendor_disclosed_incident", "address,dob,name") in preds(assess)
    assert ("NT-102", "unrelated_entity", "true") in preds(assess)  # Cobalt Logistics, found without a name
    tax, _ = run("taxonomy", level="L2", inputs=dict(ORCH_ENTITIES))
    assert {x.evidence_id for x in tax.claims[0].citations} == {"TX-OPS-TPR-BREACH", "NT-101"}
    cr, _ = run("contract-reader", inputs=dict(ORCH_ENTITIES))
    assert cr.artifacts["vendor_ref"][0]["name"] == "PrintNest Ltd"


def test_orchestrator_shaped_s4_reads_data_type_from_the_question(gw, run, h):
    q = "Has any other vendor received customer date-of-birth data in the last 12 months?"
    scope = dict(h.SCOPES["S4"])
    scope.pop("data_types")
    h.SCOPES["S4x"] = scope
    try:
        k, _ = run("transferlog-k", inputs={"entity_set": [{"entity_ids": h.VENDORS}]}, scenario="S4x",
                   objective=q, inv="INV-S4")
        o, _ = run("transferlog-o", inputs={"entity_set": [{"entity_ids": h.VENDORS}]}, scenario="S4x",
                   objective=q, inv="INV-S4")
    finally:
        h.SCOPES.pop("S4x")
    assert k.status == "failed" and o.status == "done"
    assert {s for s, p, v in preds(o) if p == "receives_field"} == {"V-07", "V-09", "V-15"}


# ── Findings: host error types and slow gateway calls ───────────────────────

async def test_forged_result_on_raw_stdout_is_agent_crashed(gw, h):
    card = h.test_card("test-forger", TEST_REGISTRY)
    with pytest.raises(AgentCrashed, match="malformed"):
        await SubprocessAgentHost(registry={**REGISTRY, **TEST_REGISTRY}).run(card, h.make_env(card), gw)


class SlowGateway:
    """The real gateway, but every tool call takes `delay` seconds (like a slow LLM provider)."""

    def __init__(self, gw, delay):
        self.gw, self.delay = gw, delay

    def call(self, *a):
        time.sleep(self.delay)
        return self.gw.call(*a)

    def __getattr__(self, name):
        return getattr(self.gw, name)


async def test_gateway_time_does_not_count_as_hanging_and_does_not_block_the_loop(gw, h):
    card = h.CARDS["taxonomy"]
    host = SubprocessAgentHost(kill_after_s=4)
    slow = SlowGateway(gw, 2.5)
    ticks = 0

    async def heartbeat():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.1)
            ticks += 1

    beat = asyncio.create_task(heartbeat())
    t0 = time.monotonic()
    res = await host.run(card, h.make_env(card, level="L2", inputs=dict(h.COBALT)), slow)
    took = time.monotonic() - t0
    beat.cancel()
    assert res.status == "done" and took > 4      # two 2.5 s calls: longer than the kill limit, not killed
    assert ticks > took * 2                         # the event loop kept running (10/s ideal; slack for busy CI)


def test_inprocess_host_still_works_for_tests(gw, h):
    card = h.CARDS["kg"]
    res = InProcessAgentHost().run_sync(card, h.make_env(card, inputs=dict(h.COBALT)), gw)
    assert res.status == "done"


# ════ Second review ════════════════════════════════════════════════════════

SEC06 = rec("SEC-06", "SEC-06. Vendors must keep Harbor Bank customer data encrypted end to end.")
TPRM02 = rec("TPRM-02", "TPRM-02. Vendors must hold current independent assurance (SOC 2 Type II or equivalent).")
TPRM04 = rec("TPRM-04", "TPRM-04. Vendors must notify Harbor Bank within 72 hours of discovery, at the notice "
             "address in their contract.")


def policy_status(res, pid):
    return [c.value for c in res.claims if c.predicate == f"policy:{pid}"]


# ── Finding: SEC-06 was 'met' on the vendor's word, never checked against the logs ──

def test_sec06_is_open_without_logs_met_with_clean_logs_breached_with_plain_fields():
    att = [claim("a1", "V-07", "attests_encryption_in_transit", "yes")]
    no_logs = run_agent(PolicyAgent, Stub(policies_get=[SEC06]), inputs={"assessment_findings": att})
    assert policy_status(no_logs, "SEC-06") == ["open_question"]

    clean = [claim("t1", "V-07", "receives_field", "name", feed_id="FD-1")]
    met = run_agent(PolicyAgent, Stub(policies_get=[SEC06]),
              inputs={"assessment_findings": att, "transfer_findings": clean})
    assert policy_status(met, "SEC-06") == ["met"]

    plain = clean + [claim("t2", "V-07", "unencrypted_transfer", "dob", feed_id="FD-3")]
    breached = run_agent(PolicyAgent, Stub(policies_get=[SEC06]),
                   inputs={"assessment_findings": att, "transfer_findings": plain})
    assert policy_status(breached, "SEC-06") == ["breached"]


# ── Finding: Policy coverage was too high with several vendors ──────────────

def test_policy_coverage_counts_each_vendor_and_rule_once():
    up = [claim("s1", "V-07", "assurance_current", "true"), claim("s2", "V-07", "assurance_current", "true")]
    res = run_agent(PolicyAgent, Stub(policies_get=[TPRM02, TPRM04]), level="L1", entity_ids=("V-07", "V-09"),
              inputs={"assessment_findings": up})
    # notice + assurance for 2 vendors = 4 items; only V-07's assurance could be evaluated
    assert res.coverage == {"accounted": 1, "in_scope": 4}


# ── Finding: a date without a year could land in the future ─────────────────

def test_date_without_year_is_never_after_the_window():
    assert find_dates("incident on 28 Dec", not_after=date(2026, 2, 11)) == [date(2025, 12, 28)]
    assert find_dates("incident on 3 Feb", not_after=date(2026, 2, 11)) == [date(2026, 2, 3)]


def test_policy_late_notice_with_yearless_discovery_date_is_breached():
    inc = rec("INC-1", "Incident record: first notice received 2026-01-05 by the Third-Party Risk Office.",
              ["V-07"], ts="2026-01-05")
    res = run_agent(PolicyAgent, Stub(policies_get=[TPRM04], incidents_search=[inc]), level="L1",
              objective="Cobalt reported a security incident on 28 Dec")
    assert ("V-07", "breach_notice_compliant", "false") in preds(res)
    assert policy_status(res, "TPRM-04") == ["breached"]


# ── Finding: AssessmentReader counted claims, not records ───────────────────

def test_assessment_coverage_counts_records_not_claims():
    q = rec("Q1", "Vendor questionnaire 2025: data encrypted in transit; no subcontractors.", ["V-07"])
    junk = rec("Q2", "Scanned page, unreadable.", ["V-07"])
    res = run_agent(AssessmentReaderAgent, Stub(assessments_get=[q, junk]), level="L1")
    assert len(res.claims) == 2 and res.coverage == {"accounted": 1, "in_scope": 2}


# ── Finding: assurance expiry moved back to the 28th ───────────────────────

def test_add_months_uses_the_last_day_of_a_shorter_month():
    assert add_months(date(2025, 5, 31), 1) == date(2025, 6, 30)
    assert add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)
    assert add_months(date(2025, 1, 15), 12) == date(2026, 1, 15)


# ── Finding: most_likely was the first feed by id, not the strongest ────────

def test_most_likely_path_is_the_most_severe_supported_feed():
    edges = [rec("E-1", "FD-1 to V-07.", ["FD-1", "V-07"], src="FD-1", relation="to", dst="V-07", status="active"),
             rec("E-3", "FD-3 to V-07.", ["FD-3", "V-07"], src="FD-3", relation="to", dst="V-07", status="active")]
    xfer = [claim("t1", "V-07", "receives_field", "name", feed_id="FD-1"),
            claim("t3", "V-07", "receives_field", "dob", feed_id="FD-3"),
            claim("t4", "V-07", "unencrypted_transfer", "dob", feed_id="FD-3")]
    res = run_agent(RiskAnalysisAgent, Stub(graph_neighbors=edges), level="L1",
              inputs={"dependency_graph": [{"roots": ["V-07"]}], "transfer_findings": xfer})
    overall = next(h for h in res.artifacts["hypotheses"] if h["hypothesis_id"] == "overall")
    assert overall["most_likely"] == "FD-3"


# ── Finding: a party in a 'shall not subcontract' clause became a subcontractor ──

def test_prohibited_subcontracting_clause_names_no_fourth_party():
    clause = rec("CT-1", "Supplier shall not subcontract any services to Acme Ltd.", ["V-07", "FP-09"],
                 contract_id="C-1")
    res = run_agent(ContractReaderAgent, Stub(contracts_get=[clause]), level="L1")
    assert ("V-07", "subcontracting", "prohibited") in preds(res)
    assert res.artifacts["vendor_ref"] == []


# ── Finding: 'five business days' gave no notice period ─────────────────────

def test_number_word_notice_period_with_business_days():
    text = "Supplier shall inform the Bank of any security incident within five business days."
    assert notice_hours(text, "L2") == "120"
    assert notice_hours("within five (5) business days", "L2") == "120"


# ── Finding: code_hash missed modules the agent imports ─────────────────────

def test_code_hash_follows_imports_and_refuses_missing_files(tmp_path, monkeypatch):
    src = Path(R.__file__).resolve().parents[2]
    shutil.copytree(src / "swarm", tmp_path / "swarm", ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(R, "_SRC", tmp_path)
    target = REGISTRY["fourth-party"]
    before = R.code_hash(target)
    shared = tmp_path / "swarm" / "agents" / "assessment_reader.py"  # imported by fourth_party.py
    shared.write_text(shared.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert R.code_hash(target) != before
    shared.unlink()
    with pytest.raises(FileNotFoundError):
        R.code_hash(target)


# ── Finding: interpreter start-up counted as the agent's own time ───────────

async def test_startup_has_its_own_limit(gw, h):
    card = h.test_card("test-chatty", TEST_REGISTRY)
    host = SubprocessAgentHost(registry={**REGISTRY, **TEST_REGISTRY}, startup_s=0.001)
    with pytest.raises(AgentKilled, match="did not start"):
        await host.run(card, h.make_env(card), gw)


async def test_slow_startup_does_not_use_the_agents_own_time(gw, h, monkeypatch):
    import swarm.agents.host as H
    # a cold start (2 s) longer than the agent's whole own-time limit (1 s)
    monkeypatch.setattr(H, "BOOTSTRAP", "import time; time.sleep(2); " + H.BOOTSTRAP)
    card = h.test_card("test-chatty", TEST_REGISTRY)
    host = SubprocessAgentHost(registry={**REGISTRY, **TEST_REGISTRY}, kill_after_s=1, startup_s=30)
    res = await host.run(card, h.make_env(card), gw)
    assert res.status == "done"


# ════ P4's demo-1 issues: the full picture at L1, and only real contradictions ════

def _demo1(run, h, level="L1"):
    out = {}
    for agent in ("taxonomy", "kg", "contract-reader", "transferlog-k", "assessment-reader"):
        out[agent], _ = run(agent, level=level, inputs=dict(h.COBALT))
    out["fourth-party"], _ = run("fourth-party", level=level,
                                 inputs={"vendor_ref": out["contract-reader"].artifacts["vendor_ref"]})
    common = {"contract_findings": out["contract-reader"].artifacts["contract_findings"],
              "assessment_findings": out["assessment-reader"].artifacts["assessment_findings"]
              + out["fourth-party"].artifacts["assessment_findings"],
              "transfer_findings": out["transferlog-k"].artifacts["transfer_findings"]}
    out["policy"], _ = run("policy", level=level, inputs={
        **h.COBALT, **common, "taxonomy_class": out["taxonomy"].artifacts["taxonomy_class"]})
    out["risk-analysis"], _ = run("risk-analysis", level=level, inputs={
        **common, "dependency_graph": out["kg"].artifacts["dependency_graph"]})
    claims = [c.model_dump(mode="json") for r in out.values() for c in r.claims]
    out["challenge"], _ = run("challenge", level=level, inputs={"claims": claims})
    return out, claims


def test_demo1_at_l1_shows_every_expected_policy_finding_and_h3(run, h):
    out, _ = _demo1(run, h, "L1")
    policy = {c.predicate: c.value for c in out["policy"].claims if c.predicate.startswith("policy:")}
    assert policy == {"policy:TPRM-04": "breached", "policy:TPRM-02": "breached", "policy:SEC-06": "breached",
                      "policy:TPRM-05": "open_question"}  # eval/expected_outcomes.yaml S1
    assert out["policy"].coverage["accounted"] == out["policy"].coverage["in_scope"]
    hyps = {x["hypothesis_id"]: x for x in out["risk-analysis"].artifacts["hypotheses"]}
    assert hyps["H-FP-01"]["status"] == "partial" and hyps["H-FP-01"]["data_types"] == ["address", "name"]
    assert hyps["overall"]["most_likely"] == "FD-3"


def test_demo1_has_exactly_the_two_real_contradictions(run, h):
    from swarm.agents.vocab import find_contradictions
    out, claims = _demo1(run, h, "L1")
    verdicts = {v["claim_id"]: v["verdict"] for v in out["challenge"].artifacts["verdicts"]}
    kept = [c for c in claims if verdicts.get(c["claim_id"]) not in ("refuted", "unsupported")]  # as the consolidator
    found = {(x["subject"], x["predicate"]) for x in find_contradictions(kept)}
    assert found == {("V-07", "breach_notice_compliant"),
                     ("V-07", "attests_encryption_in_transit vs unencrypted_transfer")}


def test_multi_valued_predicates_are_sets_and_same_value_opposite_polarity_conflicts():
    from swarm.agents.vocab import find_contradictions
    fields = [claim("a", "V-07", "receives_field", "name"), claim("b", "V-07", "receives_field", "dob")]
    paths = [claim("c", "V-07", "exposure_path", "FD-1", "refutes"), claim("d", "V-07", "exposure_path", "FD-3")]
    assert find_contradictions(fields + paths) == []
    same = [claim("e", "V-07", "exposure_path", "FD-3", "refutes")]
    assert [x["predicate"] for x in find_contradictions(paths + same)] == ["exposure_path"]
    yes_no = [claim("f", "V-07", "breach_notice_compliant", "Yes"), claim("g", "V-07", "breach_notice_compliant", "true")]
    assert find_contradictions(yes_no) == []  # one answer, written two ways


def test_subcontracting_clauses_of_one_contract_give_one_finding():
    sched = rec("CT-SCH3", "Schedule 3. Approved subcontractors: Cobalt may subcontract statement printing to "
                "PrintNest Ltd.", ["V-07", "FP-01"], contract_id="CT-07")
    main = rec("CT-S14", "14. Supplier shall not subcontract any services without the Bank's prior written consent, "
               "except to the subcontractors listed in Schedule 3.", ["V-07"], contract_id="CT-07")
    res = run_agent(ContractReaderAgent, Stub(contracts_get=[sched, main]), level="L1")
    sub = [c for c in res.claims if c.predicate == "subcontracting"]
    assert len(sub) == 1 and sub[0].value == "restricted"
    assert {x.evidence_id for x in sub[0].citations} == {"CT-SCH3", "CT-S14"}
    assert [r["entity_id"] for r in res.artifacts["vendor_ref"]] == ["FP-01"]
