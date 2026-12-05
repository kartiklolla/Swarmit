"""HTTP API (swarm.app) over the real parts, no LLM: what the UI will do, end to end."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from swarm.app import create_app

S2 = "Can PrintNest subcontract, and how fast must it notify us of a breach?"
S3 = "How many of our customers' records does Cobalt hold, by data type?"


@pytest.fixture
def client():
    with TestClient(create_app(llm=None)) as c:
        yield c


def wait_for(client, inv, check, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/api/investigations/{inv}").json()
        if check(body):
            return body
        time.sleep(0.05)
    raise AssertionError(f"{inv} stuck in {body['state']}")


def sse(text):
    """Parse an SSE body into [(id, event, data)]."""
    out = []
    for block in text.strip().split("\n\n"):
        f = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((int(f["id"]), f["event"], json.loads(f["data"])))
    return out


def test_index_and_health(client):
    assert client.get("/health").json() == {"status": "ok", "llm_configured": False,
                                            "orchestrator_llm_configured": False, "llm_available": False}
    info = client.get("/api/info").json()
    assert info["domain"] == "third_party_risk" and "S1" in info["example_objectives"]
    page = client.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]  # the UI (frontend/dist)


def test_demo_3_over_http(client):
    inv = client.post("/api/investigations", json={"objective": S3}).json()["investigation_id"]
    body = wait_for(client, inv, lambda b: b["state"] == "IN_REVIEW")
    assert [r["kind"] for r in body["open_requests"]] == ["final_review"]
    assert any(n["chain"][:1] == [["quickcount", "L1"]] for n in body["nodes"])

    review = {"decision": "approve", "by": "analyst.ana", "insight_hash": body["insight_hash"]}
    assert client.post(f"/api/investigations/{inv}/review", json=review).status_code == 409  # maker-checker
    assert client.post(f"/api/investigations/{inv}/review", json=review | {"by": "reviewer.raj"}).status_code == 200
    assert client.post(f"/api/investigations/{inv}/review", json=review | {"by": "reviewer.raj"}).status_code == 409
    wait_for(client, inv, lambda b: b["state"] == "DISSOLVED")

    events = sse(client.get(f"/api/investigations/{inv}/events").text)  # ends once the swarm has closed
    assert [e[0] for e in events] == list(range(len(events)))
    types = [e[1] for e in events]
    for t in ("investigation_created", "access_denied", "agent_quarantined", "review_decision", "grants_revoked",
              "swarm_dissolved"):
        assert t in types, t
    later = sse(client.get(f"/api/investigations/{inv}/events", headers={"Last-Event-ID": "5"}).text)
    assert later[0][0] == 6 and len(later) == len(events) - 6

    ledger = client.app.state.swarm.ledger
    (checkpoint,) = [c for c in ledger.export_checkpoints() if c["investigation_id"] == inv]
    assert checkpoint["signature"] and ledger.verify_checkpoint(checkpoint)  # signed (PLAN §8)

    quickcount = next(r for r in client.get("/api/agents").json() if r["agent_id"] == "quickcount")
    assert quickcount["quarantined"] and quickcount["score"] == 19


def test_upgrade_request_answered_over_http(client):
    inv = client.post("/api/investigations", json={"objective": S2}).json()["investigation_id"]
    body = wait_for(client, inv, lambda b: any(r["kind"] == "upgrade_approval" for r in b["open_requests"]))
    rid = body["open_requests"][0]["request_id"]
    assert client.post(f"/api/requests/{rid}", json={"decision": "approve", "by": "analyst.ana"}).status_code == 409
    assert client.post(f"/api/requests/{rid}", json={"decision": "deny", "by": "reviewer.raj"}).status_code == 200
    assert client.post(f"/api/requests/{rid}", json={"decision": "deny", "by": "reviewer.raj"}).status_code == 404
    body = wait_for(client, inv, lambda b: b["state"] == "IN_REVIEW")
    final = body["open_requests"][0]["request_id"]
    assert client.post(f"/api/requests/{final}", json={"decision": "approve", "by": "reviewer.raj"}).status_code == 409


def test_consistency_check_rerun_does_not_move_scores(client):
    def run(**extra):
        inv = client.post("/api/investigations", json={"objective": S3, **extra}).json()["investigation_id"]
        body = wait_for(client, inv, lambda b: b["state"] == "IN_REVIEW")
        client.post(f"/api/investigations/{inv}/review",
                    json={"decision": "approve", "by": "reviewer.raj", "insight_hash": body["insight_hash"]})
        wait_for(client, inv, lambda b: b["state"] == "DISSOLVED")
        calc = next(r for r in client.get("/api/agents").json() if r["agent_id"] == "exposure-calc" and r["level"] == "L1")
        return body, calc["score"]
    first, score = run()
    again, same = run(consistency_check=True)
    assert again["consistency_check"] and same == score
    assert again["decision_hash"] != first["decision_hash"]  # QuickCount is quarantined now: a different swarm


def test_vendor_without_fourth_party_recruits_none(client):
    """Atlas's contract names no subcontractor: the empty vendor_ref list must not recruit FourthParty."""
    objective = "Can Atlas Payroll subcontract, and how fast must it notify us of a breach?"
    inv = client.post("/api/investigations", json={"objective": objective}).json()["investigation_id"]
    body = wait_for(client, inv, lambda b: b["state"] == "IN_REVIEW")
    assert "third_party.fourth_party.assess" not in {n["capability"] for n in body["nodes"]}
    assert all(n["state"] == "DONE" for n in body["nodes"])
    stated = {f["predicate"]: f["value"] for f in body["insight"]["findings"] if f["subject"] == "V-03"}
    assert stated["incident_notification"] == "72" and stated["subcontracting"] == "restricted"


def test_off_topic_prompt_refused_before_any_swarm(client):
    r = client.post("/api/investigations", json={"objective": "What is the weather in Paris tomorrow?"})
    assert r.status_code == 422 and "vendor" in r.json()["detail"]
    assert client.app.state.swarm.orch.swarms == {}


def test_bad_input_and_unknown_ids(client):
    assert client.post("/api/investigations", json={"objective": ""}).status_code == 422
    assert client.post("/api/investigations", json={}).status_code == 422
    assert client.get("/api/investigations/INV-nope").status_code == 404
    assert client.get("/api/investigations/INV-nope/events").status_code == 404
    assert client.post("/api/requests/nope", json={"decision": "maybe", "by": "x"}).status_code == 422
    assert client.post("/api/requests/nope", json={"decision": "deny", "by": "x"}).status_code == 404
    assert client.post("/api/investigations/INV-nope/review", json={"decision": "approve", "by": "x"}).status_code == 404


def run_to_review(client, objective, **extra):
    inv = client.post("/api/investigations", json={"objective": objective, **extra}).json()["investigation_id"]
    body = wait_for(client, inv, lambda b: b["state"] == "IN_REVIEW")
    assert client.post(f"/api/investigations/{inv}/review", json={
        "decision": "approve", "by": "reviewer.raj", "insight_hash": body["insight_hash"]}).status_code == 200
    wait_for(client, inv, lambda b: b["state"] == "DISSOLVED")
    return inv


def chain(client, inv, capability):
    return next(n["chain"] for n in client.get(f"/api/investigations/{inv}").json()["nodes"]
                if n["capability"] == capability)


def test_reset_brings_demo_3_back_and_keeps_the_audit(client):
    first = run_to_review(client, S3)
    again = run_to_review(client, S3)
    assert chain(client, again, "exposure.count") == [["exposure-calc", "L1"]]  # learned: QuickCount quarantined
    assert client.post("/api/reset", json={"by": "analyst.ana"}).status_code == 403      # approvers only
    assert client.post("/api/reset", json={"by": "reviewer.raj"}).status_code == 200
    third = run_to_review(client, S3)
    assert chain(client, third, "exposure.count") == [["quickcount", "L1"], ["exposure-calc", "L1"]]
    listed = [i["investigation_id"] for i in client.get("/api/investigations").json()]
    assert listed == [first, again, third]                                                # history kept
    audit = client.get(f"/api/investigations/{first}/audit").json()
    assert audit["verified"] and audit["checkpoints"][0]["valid"] and audit["events"][0]["seq"] == 0


def test_reinstate_lifts_quarantine(client):
    run_to_review(client, S3)
    body = {"by": "reviewer.raj", "note": "probation"}
    assert client.post("/api/agents/quickcount/reinstate", json={"by": "analyst.ana"}).status_code == 403
    assert client.post("/api/agents/quickcount/reinstate", json=body).status_code == 200
    assert client.post("/api/agents/quickcount/reinstate", json=body).status_code == 409   # not quarantined now
    assert client.post("/api/agents/nobody/reinstate", json=body).status_code == 404
    assert not next(r for r in client.get("/api/agents").json() if r["agent_id"] == "quickcount")["quarantined"]


def test_only_approvers_answer_requests(client):
    inv = client.post("/api/investigations", json={"objective": S2}).json()["investigation_id"]
    body = wait_for(client, inv, lambda b: any(r["kind"] == "upgrade_approval" for r in b["open_requests"]))
    rid = body["open_requests"][0]["request_id"]
    r = client.post(f"/api/requests/{rid}", json={"decision": "approve", "by": "someone.else"})
    assert r.status_code == 409 and "not an approver" in r.json()["detail"]
    assert client.app.state.swarm.orch.config.approval_timeout_s == 600


def test_catalog_search_and_candidates(client):
    found = client.get("/api/catalog", params={"q": "transfer"}).json()
    assert {"transferlog-k", "transferlog-o"} <= {a["agent_id"] for a in found["agents"]}
    assert all("levels" in a and "permissions" in a for a in found["agents"])
    assert len(client.get("/api/catalog").json()["agents"]) == 15
    ranked = client.get("/api/capabilities/regulatory.notification.assess/candidates").json()
    assert ranked["chosen"] is None and "privileged" in ranked["candidates"][0]["rejected_because"]
    l3 = [c for c in client.get("/api/capabilities/evidence.contract.review/candidates").json()["candidates"]
          if c["level"] == "L3"]
    assert "Needs an LLM" in l3[0]["rejected_because"]                                     # no LLM in tests
    assert client.get("/api/capabilities/nope/candidates").status_code == 404


def test_demo_1_report_challenge_and_hypotheses(client):
    """Challenge's verdicts reach the report and audit (P2/P3 vocabulary), hypotheses render, events have times."""
    S1 = client.get("/api/info").json()["example_objectives"]["S1"]
    inv = run_to_review(client, S1)
    body = client.get(f"/api/investigations/{inv}").json()
    md = body["insight_markdown"]
    assert "None: None" not in md and "H-FD-3: V-07 via FD-3, SUPPORTED" in md and "H-FD-1" in md
    verdicts = {f["predicate"]: f["verdict"] for f in body["insight"]["findings"]}
    assert verdicts["attests_encryption_in_transit"] == "contested"                  # Cobalt's claim vs the logs
    events = client.get(f"/api/investigations/{inv}/audit").json()["events"]
    assert any(e["type"] == "claim_challenged" for e in events) and all(e["ts"] for e in events)


def test_demo_2_without_llm_keeps_l2_and_never_offers_l3(client):
    inv = client.post("/api/investigations", json={"objective": S2}).json()["investigation_id"]
    seen = []
    while True:
        body = client.get(f"/api/investigations/{inv}").json()
        for r in body["open_requests"]:
            if r["kind"] == "upgrade_approval":
                seen.append(r["payload"]["to"])
                client.post(f"/api/requests/{r['request_id']}", json={"decision": "approve", "by": "reviewer.raj"})
        if body["state"] == "IN_REVIEW":
            break
        time.sleep(0.05)
    assert seen == [["contract-reader", "L2"]]                                         # no L3 without an LLM
    node = next(n for n in body["nodes"] if n["capability"] == "evidence.contract.review")
    assert node["state"] == "GAP" and "partial answer kept from contract-reader L2" in node["reason"]
    assert {f["predicate"] for f in body["insight"]["findings"]} >= {"encryption", "audit_rights"}
    l3 = next(r for r in client.get("/api/agents").json()
              if r["agent_id"] == "contract-reader" and r["level"] == "L3")
    assert l3["score"] == 85                                                            # never tried, never punished


def test_demo_4_swap_reason_says_slow(client):
    S4 = client.get("/api/info").json()["example_objectives"]["S4"]
    inv = client.post("/api/investigations", json={"objective": S4}).json()["investigation_id"]
    while True:
        body = client.get(f"/api/investigations/{inv}").json()
        for r in body["open_requests"]:
            if r["kind"] == "upgrade_approval":
                client.post(f"/api/requests/{r['request_id']}", json={"decision": "approve", "by": "reviewer.raj"})
        if body["state"] == "IN_REVIEW":
            break
        time.sleep(0.05)
    events = client.get(f"/api/investigations/{inv}/audit").json()["events"]
    swap = [e for e in events if e["type"] == "recovery_decided" and e["payload"]["action"] == "swap"]
    assert swap and swap[-1]["payload"]["reason"].startswith("still too slow, with no usable result at L2")


# ── Option B: a separate model for the orchestrator (ORCH_LLM_*) ────────────

def _env(monkeypatch, **values):
    for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "ORCH_LLM_BASE_URL", "ORCH_LLM_API_KEY", "ORCH_LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in values.items():
        monkeypatch.setenv(k, v)


def test_orchestrator_shares_agents_llm_when_orch_model_unset(monkeypatch):
    from swarm.app import build
    _env(monkeypatch, LLM_BASE_URL="https://groq.example/v1", LLM_API_KEY="k1", LLM_MODEL="agents-model")
    s = build()
    assert s.orch_llm is s.llm and s.gateway.llm_client is s.llm


def test_orchestrator_gets_its_own_llm(monkeypatch):
    from swarm.app import build
    _env(monkeypatch, LLM_BASE_URL="https://groq.example/v1", LLM_API_KEY="k1", LLM_MODEL="agents-model",
         ORCH_LLM_BASE_URL="https://openai.example/v1", ORCH_LLM_API_KEY="k2", ORCH_LLM_MODEL="planner-model")
    s = build()
    assert (s.orch_llm.base_url, s.orch_llm.model) == ("https://openai.example/v1", "planner-model")
    assert s.gateway.llm_client is s.llm and s.llm.model == "agents-model"   # L3 agents stay on LLM_*
    assert s.orch.deps.llm is s.orch_llm and s.orch_llm.cache_dir.is_absolute()


def test_orch_model_alone_replays_the_cache_without_a_key(monkeypatch):
    from swarm.app import build
    _env(monkeypatch, ORCH_LLM_MODEL="planner-model")
    s = build()
    assert s.orch_llm.model == "planner-model" and not s.orch_llm.api_key   # judges: recorded answers only


def test_orch_key_without_model_is_refused(monkeypatch):
    import pytest
    from swarm.app import build
    _env(monkeypatch, ORCH_LLM_API_KEY="k2")
    with pytest.raises(ValueError, match="ORCH_LLM_MODEL"):
        build()



def test_l3_follows_the_agents_model_not_the_orchestrators():
    """ORCH_LLM_* configured but no LLM_* for the agents: L3 upgrades must still not be offered."""
    from swarm.orchestrator.llm import MockLLM
    with TestClient(create_app(llm=None, orch_llm=MockLLM({}))) as c:
        inv = c.post("/api/investigations", json={"objective": S2}).json()["investigation_id"]
        seen = []
        while True:
            body = c.get(f"/api/investigations/{inv}").json()
            for r in body["open_requests"]:
                if r["kind"] == "upgrade_approval":
                    seen.append(r["payload"]["to"])
                    c.post(f"/api/requests/{r['request_id']}", json={"decision": "approve", "by": "reviewer.raj"})
            if body["state"] == "IN_REVIEW":
                break
            time.sleep(0.05)
    assert ["contract-reader", "L3"] not in seen
