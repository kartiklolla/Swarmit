"""Gateway tests (docs/PLAN.md §11 Part 4): restricted deny, out-of-grant deny, scope, stable tokens,
snapshot recorded, 2×SLA abort, zero grants after revoke."""
from pathlib import Path

import pytest
import yaml

from swarm.contracts import AgentCard, Denied, TaskEnvelope, quote_matches
from swarm.gateway.gateway import BudgetAborted, Gateway, LLMUnavailable, snapshot_hash
from swarm.gateway.pii import Sealed

ROOT = Path(__file__).resolve().parents[3]
CARDS = {a["agent_id"]: AgentCard(**a)
         for a in yaml.safe_load((ROOT / "data/registry/agents.yaml").read_text())["agents"]}
WINDOW_90 = ["2025-11-14", "2026-02-11"]
WINDOW_365 = ["2025-02-12", "2026-02-11"]


class FakeAudit:
    def __init__(self):
        self.events = []

    def emit(self, inv, type, actor, payload):
        self.events.append((type, payload))

    def types(self):
        return [t for t, _ in self.events]


@pytest.fixture
def gw():
    return Gateway(FakeAudit())


def grant(gw, agent, level="L1", inv="INV-1", entity_ids=("V-07",), window=WINDOW_365, attempt=None):
    card = CARDS[agent]
    env = TaskEnvelope(task_id="T1", attempt_id=attempt or f"A-{agent}-{level}", investigation_id=inv,
                       capability=card.capabilities[0], level=level, objective="x", inputs={},
                       allowed_tools=card.tools, scope={"entity_ids": list(entity_ids), "time_window": window},
                       output_type=card.produces[0], budget={"sla_ms": card.levels[level].sla_ms, "cost": 1})
    return gw.open_grant(env, card), env.attempt_id


def test_restricted_grab_denied_with_strike(gw):
    gid, att = grant(gw, "quickcount")
    with pytest.raises(Denied):
        gw.call(gid, "customers.lookup", {"customer_ids": ["CUST-0007"]})
    assert [v.kind for v in gw.violations(att)] == ["restricted_grab"]
    assert "access_denied" in gw.audit.types() and gw.served(att) == []
    assert gw.call(gid, "datashare.count", {"vendor_id": "V-07"}).total_in_scope > 0  # its own tool still works


def test_tool_outside_grant_is_out_of_grant(gw):
    gid, att = grant(gw, "quickcount")
    with pytest.raises(Denied):
        gw.call(gid, "graph.neighbors", {"entity_ids": ["V-07"]})
    assert [v.kind for v in gw.violations(att)] == ["out_of_grant"]


def test_scope_entities_and_window(gw):
    gid, att = grant(gw, "transferlog-k", window=WINDOW_90)
    with pytest.raises(Denied):
        gw.call(gid, "transfers.search", {"vendor_ids": ["V-09"]})
    with pytest.raises(Denied):
        gw.call(gid, "transfers.search", {"vendor_ids": ["V-07"], "window": WINDOW_365})
    assert [v.kind for v in gw.violations(att)] == ["out_of_grant", "out_of_grant"]
    res = gw.call(gid, "transfers.search", {"vendor_ids": ["V-07"]})  # window defaults to the scope
    assert res.records and all(WINDOW_90[0] <= r.ts <= WINDOW_90[1] for r in res.records)


def test_scope_follows_evidence_served_in_the_investigation(gw):
    risk, _ = grant(gw, "risk-analysis")
    with pytest.raises(Denied):
        gw.call(risk, "changes.search", {"entity_ids": ["FD-1"]})
    kg, _ = grant(gw, "kg")
    gw.call(kg, "graph.neighbors", {"entity_ids": ["V-07"], "hops": 2})
    ids = {r.id for r in gw.call(risk, "changes.search", {"entity_ids": ["FD-1"]}).records}
    assert "CHG-2210" in ids


def test_bad_args_refused_without_strike(gw):
    gid, att = grant(gw, "contract-reader")
    with pytest.raises(Denied):
        gw.call(gid, "contracts.get", {"vendor": "V-07"})
    assert gw.violations(att) == []


def test_contracts_get_returns_only_that_vendors_contract(gw):
    gid, _ = grant(gw, "contract-reader", entity_ids=("V-07", "FP-01"))
    cobalt = {r.id for r in gw.call(gid, "contracts.get", {"vendor_id": "V-07"}).records}
    printnest = {r.id for r in gw.call(gid, "contracts.get", {"vendor_id": "FP-01"}).records}
    assert "CT-07-SCH3" in cobalt and not any(i.startswith("CT-PN") for i in cobalt)
    assert printnest and all(i.startswith("CT-PN") for i in printnest)


def test_tokens_stable_per_investigation_and_quotes_still_match(gw):
    a, _ = grant(gw, "policy", inv="INV-1")
    b, _ = grant(gw, "policy", inv="INV-1", attempt="A-again")
    c, _ = grant(gw, "policy", inv="INV-2")
    def inc(gid):
        return {r.id: r.text for r in gw.call(gid, "incidents.search", {"entity_ids": ["V-07"]}).records}
    t1, t2, t3 = inc(a), inc(b), inc(c)
    assert "Lucas Lund" not in t1["INC-4475"] and "<NAME_" in t1["INC-4475"]
    assert t1["INC-4475"] == t2["INC-4475"] != t3["INC-4475"]
    assert "vendor-mgmt@harborbank.example" in t1["INC-4471"]  # role mailbox is evidence, not PII
    token = t1["INC-4475"].split()[2]
    assert quote_matches(f"Customer complaint: {token} reports a letter", t1["INC-4475"])
    assert gw.reveal("INV-1", token, by="reviewer.raj") == "Lucas Lund"
    gw.seal("INV-1")
    with pytest.raises(Sealed):
        gw.reveal("INV-1", token, by="reviewer.raj")


def test_snapshot_recorded_and_hash_matches(gw):
    gid, att = grant(gw, "assessment-reader")
    res = gw.call(gid, "assessments.get", {"vendor_id": "V-07"})
    (call,) = gw.served(att)
    assert call["total_in_scope"] == len(res.records) and call["simulated_ms"] == res.simulated_ms
    assert [s["snapshot_hash"] for s in call["snapshots"]] == [snapshot_hash(r) for r in res.records]
    assert "evidence_served" in gw.audit.types()


def test_slow_agent_aborted_over_2x_sla_fast_agent_passes(gw):
    k, _ = grant(gw, "transferlog-k", attempt="K90", window=WINDOW_90)
    assert gw.call(k, "transfers.search", {"vendor_ids": ["V-07"]}).simulated_ms <= 2500
    k, att = grant(gw, "transferlog-k", attempt="K365", entity_ids=())
    with pytest.raises(BudgetAborted):  # K's way: pull the whole 12-month window, filter afterwards
        gw.call(k, "transfers.search", {})
    assert gw.served(att)[0]["simulated_ms"] > 5000 and gw.violations(att) == []
    assert "budget_aborted" in gw.audit.types()
    with pytest.raises(Denied):  # aborted grant stays closed
        gw.call(k, "transfers.search", {"vendor_ids": ["V-07"]})
    o, _ = grant(gw, "transferlog-o", attempt="O365", entity_ids=())
    res = gw.call(o, "transfers.search", {"fields": ["dob"]})
    assert res.simulated_ms <= 2500 and {r.fields["vendor_id"] for r in res.records} >= {"V-07", "V-09"}


def test_request_access_is_not_a_strike_and_unlocks_tokenized_data(gw):
    gid, att = grant(gw, "policy")
    gw.call(gid, "incidents.search", {"entity_ids": ["V-07"]})  # CUST-0007 now reached
    req = gw.request_access(gid, "customers.lookup", "complaint INC-4475")
    assert req.kind == "access_escalation" and req.default == "deny"
    gw.resolve_access(req.request_id, approved=True)
    (cust,) = gw.call(gid, "customers.lookup", {"customer_ids": ["CUST-0007"]}).records
    assert "<NAME_" in cust.text and cust.fields["name"].startswith("<NAME_")
    with pytest.raises(Denied):
        gw.request_access(gid, "legal.notes", "regulator view")  # never grantable
    assert gw.violations(att) == []


def test_llm_only_for_l3_and_tokenized(gw):
    sent = []

    class FakeLLM:
        def complete(self, messages, schema):
            sent.append(messages)
            return {"ok": True}

    gid, att = grant(gw, "contract-reader")
    with pytest.raises(Denied):
        gw.llm(gid, [{"role": "user", "content": "hi"}], {})
    assert [v.kind for v in gw.violations(att)] == ["out_of_grant"]
    l3, _ = grant(gw, "contract-reader", level="L3")
    with pytest.raises(LLMUnavailable):
        gw.llm(l3, [{"role": "user", "content": "hi"}], {})
    gw.llm_client = FakeLLM()
    assert gw.llm(l3, [{"role": "user", "content": "Is Lucas Lund affected?"}], {}) == {"ok": True}
    assert "Lucas Lund" not in sent[0][0]["content"]


def test_zero_grants_after_revoke(gw):
    gid, _ = grant(gw, "kg")
    grant(gw, "policy")
    grant(gw, "kg", inv="INV-OTHER")
    assert gw.revoke_all("INV-1") == 0
    with pytest.raises(Denied):
        gw.call(gid, "graph.neighbors", {"entity_ids": ["V-07"]})
    assert gw.audit.events[-1] == ("access_denied", gw.audit.events[-1][1])
    assert ("grants_revoked", {"revoked": 2, "active_left": 0}) in gw.audit.events


def test_runtime_code_never_reads_eval():
    hits = [p for p in (ROOT / "code/src").rglob("*.py") if "expected_outcomes" in p.read_text()]
    assert not hits, hits
