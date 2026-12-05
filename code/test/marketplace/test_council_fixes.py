"""Fixes from the pre-demo review: timestamped events, strike scores, swap reason, rehearsal reset."""
from swarm.contracts import Violation
from swarm.marketplace import AuditLedger, MarketplaceService, Registry
from swarm.marketplace.audit import event_body, event_hash, verify_events

from pathlib import Path

REGISTRY = Path(__file__).resolve().parents[3] / "data" / "registry"


def market():
    return MarketplaceService(Registry.from_registry_dir(REGISTRY), AuditLedger())


def test_events_are_timestamped_and_the_time_is_hashed():
    ledger = AuditLedger()
    ledger.emit("inv", "investigation_created", "orchestrator", {})
    (e,) = ledger.events("inv")
    assert e.ts.endswith("+00:00") and ledger.verify("inv")
    forged = e.model_copy(update={"ts": "2020-01-01T00:00:00.000+00:00"})
    assert not verify_events("inv", [forged])             # editing the time breaks the chain
    untimed = forged.model_copy(update={"ts": ""})
    untimed.hash = event_hash(event_body(untimed), untimed.prev_hash)
    assert verify_events("inv", [untimed])                # chains without times still verify


def test_trust_strike_event_carries_scores_before_and_after():
    m = market()
    m.record_violations([Violation(kind="restricted_grab", agent_id="quickcount", attempt_id="a1", detail="x")], "inv")
    strike = next(e for e in m.audit.events("inv") if e.type == "score_changed")
    assert strike.payload["scores"] == {"L1:exposure.count": [92, 28]}


def test_reset_scores_restores_seeds_and_lifts_quarantine():
    m = market()
    m.record_violations([Violation(kind="restricted_grab", agent_id="quickcount", attempt_id="a1", detail="x")], "inv")
    m.record_violations([Violation(kind="restricted_grab", agent_id="quickcount", attempt_id="a2", detail="x")], "inv")
    assert m.is_quarantined("quickcount")
    m.reset_scores("reviewer.raj")
    assert not m.is_quarantined("quickcount") and m.score(("quickcount", "L1"), "exposure.count") == 92
    assert m.audit.events("marketplace")[-1].payload["reset"] is True
