import json
import threading

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from swarm.contracts import Violation
from swarm.marketplace import GENESIS, P1_EVENT_TYPES, AuditLedger, verify_events

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from p1_support import ledger, market, mk, registry  # noqa: E402,F401  (fixtures)


def _fill(ledger, inv="inv-1", n=5):
    for i in range(n):
        ledger.emit(inv, "agent_selected", "marketplace", {"i": i, "nested": {"x": [i, 0.5]}})


def test_chain_links_and_verifies(ledger):
    _fill(ledger)
    events = ledger.events("inv-1")
    assert [e.seq for e in events] == list(range(5))
    assert events[0].prev_hash == GENESIS
    assert all(b.prev_hash == a.hash for a, b in zip(events, events[1:], strict=False))
    assert ledger.verify("inv-1") and ledger.verify("empty-chain")


def test_tampered_payload_fails(ledger):
    _fill(ledger)
    ledger._chains["inv-1"][2].payload["i"] = 99
    assert not ledger.verify("inv-1")


def test_tampered_link_fails(ledger):
    _fill(ledger)
    ledger._chains["inv-1"][3].prev_hash = "f" * 64
    assert not ledger.verify("inv-1")


def test_recomputed_hash_still_breaks_next_link(ledger):
    from swarm.marketplace.audit import event_body, event_hash
    _fill(ledger)
    e = ledger._chains["inv-1"][1]
    e.actor = "mallory"
    e.hash = event_hash(event_body(e), e.prev_hash)
    assert not ledger.verify("inv-1")


@pytest.mark.parametrize("mutate", [lambda c: c.pop(2), lambda c: c.reverse(), lambda c: c.insert(1, c[3])])
def test_removed_or_reordered_events_fail(ledger, mutate):
    # dropping only the tail leaves a valid prefix; test_checkpoint_detects_truncation covers that case
    _fill(ledger)
    mutate(ledger._chains["inv-1"])
    assert not ledger.verify("inv-1")


def test_returned_events_are_copies(ledger):
    _fill(ledger)
    ledger.events("inv-1")[0].payload["i"] = 42
    payload = {"k": [1]}
    ledger.emit("inv-1", "score_changed", "m", payload)
    payload["k"].append(2)
    assert ledger.verify("inv-1")
    assert ledger.events("inv-1")[-1].payload == {"k": [1]}


def test_independent_chains(ledger):
    _fill(ledger, "a", 3)
    _fill(ledger, "b", 2)
    ledger._chains["a"][0].payload["i"] = 7
    assert not ledger.verify("a") and ledger.verify("b")
    assert ledger.investigations() == ["a", "b"]


def test_unknown_event_type_rejected(ledger):
    with pytest.raises(ValueError):
        ledger.emit("x", "made_up_event", "m", {})


def test_concurrent_emit_keeps_single_chain(ledger):
    def worker(t):
        for i in range(50):
            ledger.emit("inv-c", "tool_call", f"t{t}", {"i": i})
    threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    events = ledger.events("inv-c")
    assert len(events) == 400 and ledger.verify("inv-c")


def test_checkpoint_export_and_signature(tmp_path):
    ledger = AuditLedger(signer=Ed25519PrivateKey.generate())
    _fill(ledger)
    cp = ledger.checkpoint("inv-1")
    assert cp["seq"] == 5 and cp["events"] == 6 and cp["signature"]
    assert ledger.events("inv-1")[-1].type == "audit_checkpoint"
    assert ledger.events("inv-1")[-1].payload["covers_seq"] == 4
    assert ledger.verify_checkpoint(cp)
    out = tmp_path / "checkpoints.jsonl"
    records = ledger.export_checkpoints(out)
    assert [json.loads(line) for line in out.read_text().splitlines()] == records
    forged = {**cp, "head_hash": "0" * 64}
    assert not ledger.verify_checkpoint(forged)
    bad_sig = {**cp, "events": 7}
    assert not ledger.verify_checkpoint(bad_sig)


def test_checkpoint_detects_truncation(ledger):
    _fill(ledger)
    cp = ledger.checkpoint("inv-1")
    ledger._chains["inv-1"].pop()
    assert ledger.verify("inv-1")  # what's left is still a valid prefix...
    assert not ledger.verify_checkpoint(cp)  # ...but the sealed head is gone


def test_verify_events_rejects_wrong_investigation(ledger):
    _fill(ledger)
    assert verify_events("inv-1", ledger.events("inv-1"))
    assert not verify_events("other", ledger.events("inv-1"))


def test_marketplace_emits_only_p1_event_types(market, ledger, mk):
    ctx = {"investigation_id": "inv-p1"}
    market.select("exposure.count", ctx)
    market.select("regulatory.notification.assess", ctx)
    market.grade(mk.envelope(investigation_id="inv-p1"), mk.result([mk.claim("c1", "E9", "x", "x")]), [])
    v = Violation(kind="restricted_grab", agent_id="QuickCount", attempt_id="q", detail="customers")
    market.on_failure(("QuickCount", "L1"), None, [v], [], ctx=ctx)
    market.reinstate("QuickCount", by="reviewer", investigation_id="inv-p1")
    market.settle("inv-p1", [{"attempt_id": "a1", "listing": ["ContractReader", "L1"]}])
    ledger.checkpoint("inv-p1")
    types = {e.type for e in ledger.events("inv-p1")}
    assert types <= P1_EVENT_TYPES
    assert types == P1_EVENT_TYPES  # and every P1 event type is exercised
    assert ledger.verify("inv-p1")
