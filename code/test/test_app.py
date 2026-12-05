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
    assert client.get("/health").json() == {"status": "ok", "llm_configured": False}
    info = client.get("/api/info").json()
    assert info["domain"] == "third_party_risk" and "S1" in info["example_objectives"]
    assert client.get("/").json() == info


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


def test_bad_input_and_unknown_ids(client):
    assert client.post("/api/investigations", json={"objective": ""}).status_code == 422
    assert client.post("/api/investigations", json={}).status_code == 422
    assert client.get("/api/investigations/INV-nope").status_code == 404
    assert client.get("/api/investigations/INV-nope/events").status_code == 404
    assert client.post("/api/requests/nope", json={"decision": "maybe", "by": "x"}).status_code == 422
    assert client.post("/api/requests/nope", json={"decision": "deny", "by": "x"}).status_code == 404
    assert client.post("/api/investigations/INV-nope/review", json={"decision": "approve", "by": "x"}).status_code == 404
