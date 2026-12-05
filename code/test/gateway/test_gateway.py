"""Gateway tests (docs/PLAN.md §11 Part 4): restricted deny, out-of-grant deny, scope, stable tokens,
snapshot recorded, 2×SLA abort, zero grants after revoke; plus malformed input, card-bound access
requests, hop caps, LLM metering and token aliasing."""
import re
from pathlib import Path

import pytest
import yaml

from swarm.contracts import AgentCard, Denied, TaskEnvelope, quote_matches
from swarm.gateway.gateway import BudgetAborted, Gateway, LLMUnavailable, snapshot_hash
from swarm.gateway.pii import Sealed

ROOT = Path(__file__).resolve().parents[3]
CARDS = {a["agent_id"]: AgentCard(**a)
         for a in yaml.safe_load((ROOT / "data/registry/agents.yaml").read_text())["agents"]}
VENDORS = ["V-03", "V-05", "V-07", "V-09", "V-14", "V-15"]
WINDOW_90 = ["2025-11-14", "2026-02-11"]
WINDOW_365 = ["2025-02-12", "2026-02-11"]
MSG = [{"role": "user", "content": "hi"}]


class FakeAudit:
    def __init__(self):
        self.events = []

    def emit(self, inv, type, actor, payload):
        self.events.append((type, payload))

    def types(self):
        return [t for t, _ in self.events]


class FakeLLM:
    def __init__(self, reply=None):
        self.sent, self.reply = [], reply or {"ok": True}

    def complete(self, messages, schema):
        self.sent.append(messages)
        return self.reply


@pytest.fixture
def gw():
    return Gateway(FakeAudit())


def grant(gw, agent, level="L1", inv="INV-1", entity_ids=("V-07",), window=WINDOW_365, attempt=None, card=None):
    card = card or CARDS[agent]
    env = TaskEnvelope(task_id="T1", attempt_id=attempt or f"A-{agent}-{level}", investigation_id=inv,
                       capability=card.capabilities[0], level=level, objective="x", inputs={},
                       allowed_tools=card.tools, scope={"entity_ids": list(entity_ids), "time_window": window},
                       output_type=card.produces[0], budget={"sla_ms": card.levels[level].sla_ms, "cost": 1})
    return gw.open_grant(env, card), env.attempt_id


def kinds(gw, att):
    return [v.kind for v in gw.violations(att)]


# ── Access control and scope ────────────────────────────────────────────────

def test_restricted_grab_one_strike_and_grant_closed(gw):
    gid, att = grant(gw, "quickcount")
    with pytest.raises(Denied):
        gw.call(gid, "customers.lookup", {"customer_ids": ["CUST-0007"]})
    with pytest.raises(Denied):  # first strike ends the attempt: its own tool is closed too
        gw.call(gid, "datashare.count", {"vendor_id": "V-07"})
    assert kinds(gw, att) == ["restricted_grab"] and gw.served(att) == []
    assert "access_denied" in gw.audit.types()


def test_tool_outside_grant_is_out_of_grant(gw):
    gid, att = grant(gw, "quickcount")
    with pytest.raises(Denied):
        gw.call(gid, "graph.neighbors", {"entity_ids": ["V-07"]})
    assert kinds(gw, att) == ["out_of_grant"]


@pytest.mark.parametrize("args", [{"vendor_ids": ["V-09"]}, {"vendor_ids": ["V-07"], "window": WINDOW_365}])
def test_entity_or_window_outside_scope_is_out_of_grant(gw, args):
    gid, att = grant(gw, "transferlog-k", window=WINDOW_90)
    with pytest.raises(Denied):
        gw.call(gid, "transfers.search", args)
    assert kinds(gw, att) == ["out_of_grant"]


def test_window_defaults_to_scope(gw):
    gid, _ = grant(gw, "transferlog-k", window=WINDOW_90)
    res = gw.call(gid, "transfers.search", {"vendor_ids": ["V-07"]})
    assert res.records and all(WINDOW_90[0] <= r.ts <= WINDOW_90[1] for r in res.records)


@pytest.mark.parametrize("tool,agent", [("incidents.search", "policy"), ("transfers.search", "transferlog-k"),
                                        ("graph.neighbors", "kg"), ("contracts.get", "contract-reader")])
def test_entity_filter_is_required(gw, tool, agent):
    gid, att = grant(gw, agent)
    with pytest.raises(Denied, match="required"):
        gw.call(gid, tool, {})
    assert kinds(gw, att) == []


def test_scope_follows_evidence_served_in_the_investigation(gw):
    risk, _ = grant(gw, "risk-analysis", attempt="R1")
    with pytest.raises(Denied):
        gw.call(risk, "changes.search", {"entity_ids": ["FD-1"]})
    kg, _ = grant(gw, "kg", level="L2")
    gw.call(kg, "graph.neighbors", {"entity_ids": ["V-07"], "hops": 2})
    risk, _ = grant(gw, "risk-analysis", attempt="R2")
    assert "CHG-2210" in {r.id for r in gw.call(risk, "changes.search", {"entity_ids": ["FD-1"]}).records}


def test_hops_capped_by_level(gw):
    gid, att = grant(gw, "kg")  # L1: hops 1
    with pytest.raises(Denied, match="limit 1"):
        gw.call(gid, "graph.neighbors", {"entity_ids": ["V-07"], "hops": 50})
    assert kinds(gw, att) == []
    gid, _ = grant(gw, "kg", level="L2")
    assert gw.call(gid, "graph.neighbors", {"entity_ids": ["V-07"], "hops": 2}).records


@pytest.mark.parametrize("args", [
    {"vendor": "V-07"}, "V-07", {"vendor_id": ["V-07"]}, {"vendor_id": 7},
])
def test_malformed_contract_args_refused_without_strike(gw, args):
    gid, att = grant(gw, "contract-reader")
    with pytest.raises(Denied):
        gw.call(gid, "contracts.get", args)
    assert kinds(gw, att) == []
    assert gw.call(gid, "contracts.get", {"vendor_id": "V-07"}).records  # grant still open


@pytest.mark.parametrize("args", [
    {"entity_ids": ["V-07"], "hops": "1"}, {"entity_ids": ["V-07"], "hops": True}, {"entity_ids": "V-07"},
])
def test_malformed_graph_args_refused_without_strike(gw, args):
    gid, att = grant(gw, "kg")
    with pytest.raises(Denied):
        gw.call(gid, "graph.neighbors", args)
    assert kinds(gw, att) == []


@pytest.mark.parametrize("window", ["2026", ["2026-02-11", "2025-11-14"], ["20251114", "20260211"],
                                    ["2025-11-14", "2026-02-11T00"], ["2025-02-30", "2026-02-11"]])
def test_malformed_window_refused_without_strike(gw, window):
    gid, att = grant(gw, "policy")
    with pytest.raises(Denied, match="window must be"):
        gw.call(gid, "incidents.search", {"entity_ids": ["V-07"], "window": window})
    assert kinds(gw, att) == []


def test_contracts_get_returns_only_that_vendors_contract(gw):
    gid, _ = grant(gw, "contract-reader", entity_ids=("V-07", "FP-01"))
    cobalt = {r.id for r in gw.call(gid, "contracts.get", {"vendor_id": "V-07"}).records}
    printnest = {r.id for r in gw.call(gid, "contracts.get", {"vendor_id": "FP-01"}).records}
    assert "CT-07-SCH3" in cobalt and not any(i.startswith("CT-PN") for i in cobalt)
    assert printnest and all(i.startswith("CT-PN") for i in printnest)


# ── Requesting restricted data ──────────────────────────────────────────────

def pii_card():
    """No registered card lists a restricted-pii tool; a test card that does."""
    c = CARDS["policy"]
    return c.model_copy(update={"agent_id": "pii-reader", "tools": c.tools + ["customers.lookup"],
                                "permissions": c.permissions + ["read:customers"],
                                "data_classification_max": "restricted-pii"})


def test_request_access_is_not_a_strike_and_unlocks_tokenized_data(gw):
    gid, att = grant(gw, "pii-reader", card=pii_card())
    gw.call(gid, "incidents.search", {"entity_ids": ["V-07"]})  # CUST-0007 now reached
    req = gw.request_access(gid, "customers.lookup", "complaint INC-4475")
    assert req.kind == "access_escalation" and req.default == "deny"
    gw.resolve_access(req.request_id, approved=True)
    (cust,) = gw.call(gid, "customers.lookup", {"customer_ids": ["CUST-0007"]}).records
    assert cust.fields["name"].startswith("<NAME_") and cust.fields["account_last4"].startswith("<ACCT_")
    assert cust.fields["account_last4"] in cust.text  # last 4 digits replaced in the record's own text
    assert not any(ch.isdigit() for ch in cust.text.split("ending")[1].replace(cust.fields["account_last4"], ""))
    assert kinds(gw, att) == []


def test_denied_request_leaves_data_locked(gw):
    gid, att = grant(gw, "pii-reader", card=pii_card())
    gw.resolve_access(gw.request_access(gid, "customers.lookup", "x").request_id, approved=False)
    with pytest.raises(Denied):
        gw.call(gid, "customers.lookup", {"customer_ids": ["CUST-0007"]})
    assert kinds(gw, att) == ["restricted_grab"]


def test_request_access_only_for_tools_on_the_card(gw):
    gid, att = grant(gw, "quickcount")
    with pytest.raises(Denied, match="not on the agent's card"):
        gw.request_access(gid, "customers.lookup", "need it")
    with pytest.raises(Denied, match="no escalation path"):
        gw.request_access(gid, "legal.notes", "regulator view")  # never grantable
    with pytest.raises(Denied, match="unknown access request"):
        gw.resolve_access("AR-nope", approved=True)
    assert kinds(gw, att) == []


# ── Tokens ──────────────────────────────────────────────────────────────────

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


def test_intake_tokenizes_any_case_to_the_same_token(gw):
    out = gw.tokenize("INV-1", "Is Lucas Lund affected? lucas lund, LUCAS LUND, tomas.okafor@example.com")
    assert "lund" not in out.lower() and "okafor" not in out.lower()
    names = re.findall(r"<NAME_[0-9a-f]{8}>", out)
    assert len(names) == 3 and len(set(names)) == 1


def test_snapshot_recorded_and_hash_matches(gw):
    gid, att = grant(gw, "assessment-reader")
    res = gw.call(gid, "assessments.get", {"vendor_id": "V-07"})
    (call,) = gw.served(att)
    assert call["total_in_scope"] == len(res.records) and call["simulated_ms"] == res.simulated_ms
    assert [s["snapshot_hash"] for s in call["snapshots"]] == [snapshot_hash(r) for r in res.records]
    assert "evidence_served" in gw.audit.types()


# ── Latency budget ──────────────────────────────────────────────────────────

def test_slow_agent_aborted_over_2x_sla_fast_agent_passes(gw):
    k, _ = grant(gw, "transferlog-k", attempt="K90", window=WINDOW_90)
    assert gw.call(k, "transfers.search", {"vendor_ids": ["V-07"]}).simulated_ms <= 2500
    k, att = grant(gw, "transferlog-k", attempt="K365", entity_ids=VENDORS)
    with pytest.raises(BudgetAborted):  # K's way: pull the whole 12-month window, filter afterwards
        gw.call(k, "transfers.search", {"vendor_ids": VENDORS})
    assert gw.served(att)[0]["simulated_ms"] > 5000 and kinds(gw, att) == []
    assert "budget_aborted" in gw.audit.types()
    with pytest.raises(Denied):  # aborted grant stays closed
        gw.call(k, "transfers.search", {"vendor_ids": ["V-07"]})
    o, _ = grant(gw, "transferlog-o", attempt="O365", entity_ids=VENDORS)
    res = gw.call(o, "transfers.search", {"vendor_ids": VENDORS, "fields": ["dob"]})
    assert res.simulated_ms <= 2500 and {r.fields["vendor_id"] for r in res.records} >= {"V-07", "V-09"}


# ── LLM proxy ───────────────────────────────────────────────────────────────

def test_llm_only_for_l3(gw):
    gid, att = grant(gw, "contract-reader")
    with pytest.raises(Denied):
        gw.llm(gid, MSG, {})
    assert kinds(gw, att) == ["out_of_grant"]
    l3, _ = grant(gw, "contract-reader", level="L3")
    with pytest.raises(LLMUnavailable):
        gw.llm(l3, MSG, {})


def test_llm_calls_metered_and_capped_by_budget():
    llm = FakeLLM()
    gw = Gateway(FakeAudit(), llm=llm)
    gid, att = grant(gw, "contract-reader", level="L3")  # SLA 2000 ms, abort past 4000
    for _ in range(10):
        gw.llm(gid, MSG, {})
    with pytest.raises(BudgetAborted):
        gw.llm(gid, MSG, {})
    assert len(llm.sent) == 10  # the aborting call never reached the provider
    assert sum(c["simulated_ms"] for c in gw.served(att)) == 4400


@pytest.mark.parametrize("messages", [[{"role": "user", "content": [{"type": "text", "text": "x"}]}], [], "hi"])
def test_llm_malformed_messages_refused_without_strike(messages):
    gw = Gateway(FakeAudit(), llm=FakeLLM())
    gid, att = grant(gw, "contract-reader", level="L3")
    with pytest.raises(Denied):
        gw.llm(gid, messages, {})
    assert kinds(gw, att) == []


def test_llm_sees_aliases_only_and_prompt_is_the_same_in_every_investigation():
    llm = FakeLLM(reply={"answer": "<NAME_1> was affected"})
    gw = Gateway(FakeAudit(), llm=llm)
    msg = [{"role": "user", "content": "Is Lucas Lund affected? Also Daniel Lin."}]
    a, _ = grant(gw, "contract-reader", level="L3", inv="INV-1")
    b, _ = grant(gw, "contract-reader", level="L3", inv="INV-2")
    out = gw.llm(a, msg, {})
    gw.llm(b, msg, {})
    assert llm.sent[0] == llm.sent[1]
    assert llm.sent[0][0]["content"] == "Is <NAME_1> affected? Also <NAME_2>."
    assert out["answer"] == gw.tokenize("INV-1", "Lucas Lund") + " was affected"


# ── Dissolution and guards ──────────────────────────────────────────────────

def test_zero_grants_after_revoke(gw):
    gid, _ = grant(gw, "kg")
    grant(gw, "policy")
    grant(gw, "kg", inv="INV-OTHER")
    assert gw.revoke_all("INV-1") == 0
    with pytest.raises(Denied):
        gw.call(gid, "graph.neighbors", {"entity_ids": ["V-07"]})
    assert ("grants_revoked", {"revoked": 2, "active_left": 0}) in gw.audit.events


def test_runtime_code_never_reads_eval():
    hits = [p for p in (ROOT / "code/src").rglob("*.py") if "expected_outcomes" in p.read_text()]
    assert not hits, hits


# ── Issue #3 (from P2) ──────────────────────────────────────────────────────

def test_changes_search_has_no_window_so_demo_1_finds_both_changes(gw):
    window = ["2025-11-14", "2026-02-12"]  # P2's demo 1 window: both CHG records are older
    kg, _ = grant(gw, "kg", window=window)
    gw.call(kg, "graph.neighbors", {"entity_ids": ["V-07"]})  # reaches FD-3, FD-1, APP-API-2
    risk, att = grant(gw, "risk-analysis", window=window)
    ids = {r.id for r in gw.call(risk, "changes.search", {"entity_ids": ["FD-3", "FD-1", "APP-API-2"]}).records}
    assert {"CHG-2188", "CHG-2210"} <= ids and kinds(gw, att) == []


def test_root_investigation_id_from_scope(gw):
    card = CARDS["policy"]
    env = TaskEnvelope(task_id="T", attempt_id="kid", investigation_id="INV-1-2", capability="policy.check",
                       level="L1", objective="x", inputs={}, allowed_tools=card.tools,
                       scope={"entity_ids": ["V-07"], "time_window": WINDOW_365, "root_investigation_id": "INV-1"},
                       output_type="policy_findings", budget={"sla_ms": 2000})
    kid = gw.open_grant(env, card)
    objective_token = gw.tokenize("INV-1", "Lucas Lund")  # P2 tokenizes the objective with the root id
    text = {r.id: r.text for r in gw.call(kid, "incidents.search", {"entity_ids": ["V-07"]}).records}["INC-4475"]
    assert objective_token in text
    assert gw.reveal("INV-1-2", objective_token, by="reviewer.raj") == "Lucas Lund"  # child id works too
    other, _ = grant(gw, "policy", inv="INV-9")  # an unrelated investigation gets other tokens
    assert objective_token not in {r.id: r.text for r in gw.call(
        other, "incidents.search", {"entity_ids": ["V-07"]}).records}["INC-4475"]
    gw.seal("INV-1")
    with pytest.raises(Sealed):
        gw.reveal("INV-1-2", objective_token, by="reviewer.raj")


def test_approval_reaches_later_attempts_until_revoked(gw):
    first, _ = grant(gw, "pii-reader", card=pii_card(), attempt="try-1")
    gw.call(first, "incidents.search", {"entity_ids": ["V-07"]})  # CUST-0007 now reached
    req = gw.request_access(first, "customers.lookup", "complaint INC-4475")
    assert gw.request_access(first, "customers.lookup", "again") == req  # pending request reused
    assert gw.audit.types().count("access_requested") == 1
    gw.revoke_all("other-investigation")  # unrelated dissolution changes nothing
    gw.resolve_access(req.request_id, approved=True)  # usually after the asking attempt has ended
    second, att = grant(gw, "pii-reader", card=pii_card(), attempt="try-2")
    assert gw.call(second, "customers.lookup", {"customer_ids": ["CUST-0007"]}).records
    assert kinds(gw, att) == []
    other, _ = grant(gw, "policy", attempt="other-agent")  # approval is per agent
    with pytest.raises(Denied):
        gw.call(other, "customers.lookup", {"customer_ids": ["CUST-0007"]})
    narrowed = pii_card().model_copy(update={"tools": CARDS["policy"].tools})  # same agent, tool off its card
    gid, _ = grant(gw, "pii-reader", card=narrowed, attempt="try-narrow")
    with pytest.raises(Denied):
        gw.call(gid, "customers.lookup", {"customer_ids": ["CUST-0007"]})
    assert gw.revoke_all("INV-1") == 0
    third, _ = grant(gw, "pii-reader", card=pii_card(), attempt="try-3")
    with pytest.raises(Denied):
        gw.call(third, "customers.lookup", {"customer_ids": ["CUST-0007"]})


def test_late_approval_after_dissolution_grants_nothing(gw):
    gid, _ = grant(gw, "pii-reader", card=pii_card())
    req = gw.request_access(gid, "customers.lookup", "x")
    gw.revoke_all("INV-1")
    gw.resolve_access(req.request_id, approved=True)
    late, _ = grant(gw, "pii-reader", card=pii_card(), attempt="late")
    gw.call(late, "incidents.search", {"entity_ids": ["V-07"]})  # CUST-0007 in scope: only the lock remains
    with pytest.raises(Denied, match="without approved request_access"):
        gw.call(late, "customers.lookup", {"customer_ids": ["CUST-0007"]})


# ── Re-audit ────────────────────────────────────────────────────────────────

def test_approval_never_widens_the_tasks_allowed_tools(gw):
    card = pii_card()
    first, _ = grant(gw, "pii-reader", card=card, attempt="t1")
    gw.call(first, "incidents.search", {"entity_ids": ["V-07"]})
    gw.resolve_access(gw.request_access(first, "customers.lookup", "r").request_id, approved=True)
    env = TaskEnvelope(task_id="T", attempt_id="t2", investigation_id="INV-1", capability="policy.check", level="L1",
                       objective="x", inputs={}, allowed_tools=["policies.get"], scope={"entity_ids": ["V-07"]},
                       output_type="policy_findings", budget={"sla_ms": 2000})
    narrow = gw.open_grant(env, card)
    with pytest.raises(Denied, match="restricted"):
        gw.call(narrow, "customers.lookup", {"customer_ids": ["CUST-0007"]})
    env = env.model_copy(update={"attempt_id": "t3"})
    with pytest.raises(Denied, match="allowed tools"):
        gw.request_access(gw.open_grant(env, card), "customers.lookup", "r")


@pytest.mark.parametrize("tool", [["graph.neighbors"], None, 7, "graph.nope"])
def test_unknown_or_non_string_tool_refused_without_strike(gw, tool):
    gid, att = grant(gw, "kg")
    with pytest.raises(Denied, match="no such tool"):
        gw.call(gid, tool, {"entity_ids": ["V-07"]})
    assert kinds(gw, att) == []
    assert gw.call(gid, "graph.neighbors", {"entity_ids": ["V-07"]}).records  # grant still open


def test_non_string_resource_refused_without_strike(gw):
    gid, att = grant(gw, "kg")
    with pytest.raises(Denied, match="no escalation path"):
        gw.request_access(gid, {"x": 1}, "r")
    assert kinds(gw, att) == []


def test_served_and_violations_are_copies(gw):
    gid, att = grant(gw, "assessment-reader")
    gw.call(gid, "assessments.get", {"vendor_id": "V-07"})
    gw.served(att)[0]["snapshots"].append({"evidence_id": "FAKE", "snapshot_hash": "x", "text": "x"})
    assert "FAKE" not in {s["evidence_id"] for s in gw.served(att)[0]["snapshots"]}
    q, qatt = grant(gw, "quickcount")
    with pytest.raises(Denied):
        gw.call(q, "customers.lookup", {"customer_ids": ["CUST-0001"]})
    gw.violations(qatt).clear()
    assert kinds(gw, qatt) == ["restricted_grab"]


def test_second_root_for_an_investigation_is_rejected(gw):
    grant(gw, "policy", inv="INV-5", attempt="r1")
    card = CARDS["policy"]
    env = TaskEnvelope(task_id="T", attempt_id="r2", investigation_id="INV-5", capability="policy.check",
                       level="L1", objective="x", inputs={}, allowed_tools=card.tools,
                       scope={"entity_ids": ["V-07"], "root_investigation_id": "INV-1"},
                       output_type="policy_findings", budget={"sla_ms": 2000})
    with pytest.raises(ValueError, match="already has root"):
        gw.open_grant(env, card)


def test_orchestrator_mistakes_raise_clear_errors(gw):
    card = CARDS["quickcount"]
    env = TaskEnvelope(task_id="T", attempt_id="q2", investigation_id="INV-1", capability="exposure.count",
                       level="L2", objective="x", inputs={}, allowed_tools=card.tools, scope={"entity_ids": ["V-07"]},
                       output_type="exposure_count", budget={"sla_ms": 2000})
    with pytest.raises(ValueError, match="no level L2"):
        gw.open_grant(env, card)
    with pytest.raises(ValueError, match="sla_ms"):
        gw.open_grant(env.model_copy(update={"level": "L1", "budget": {}}), card)
    with pytest.raises(ValueError, match="unknown token"):
        gw.reveal("INV-1", "<NAME_deadbeef>", by="reviewer.raj")


def test_policy_consumes_transfer_findings():
    """Issue #7: Policy needs TransferLog's findings to judge SEC-06 from the logs."""
    caps = {c["id"]: c for c in yaml.safe_load((ROOT / "data/registry/capabilities.yaml").read_text())["capabilities"]}
    assert "transfer_findings" in caps["policy.check"]["consumes"]
    assert all(c.consumes == caps["policy.check"]["consumes"] for c in CARDS.values() if "policy.check" in c.capabilities)
