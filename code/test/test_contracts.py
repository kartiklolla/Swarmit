from typing import get_args

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from swarm.contracts import (AUDIT_COVERAGE, AgentResult, Citation, Claim, EventType, canonical_json,
                             quote_matches, sign_result, verify_result)


def _result(quote: str) -> AgentResult:
    claim = Claim(claim_id="c1", subject="vendor:V-07", predicate="transfers_unencrypted",
                  polarity="supports", statement="FD-3 sends DOB unencrypted",
                  citations=[Citation(evidence_id="TR-1", snapshot_hash="h", quote=quote)])
    return AgentResult(status="done", claims=[claim], artifacts={}, coverage={"accounted": 1, "in_scope": 1})


def test_tokenized_quote_matches_snapshot():
    snapshot = "Feed FD-3 for <CUST_ab12cd34>:  field dob,  encrypted=false."
    assert quote_matches("field DOB, encrypted=FALSE", snapshot)
    assert quote_matches("<CUST_ab12cd34>", snapshot)
    assert not quote_matches("encrypted=true", snapshot)
    assert not quote_matches("  ", snapshot)


def test_canonical_json_is_order_and_float_stable():
    assert canonical_json({"b": 1.000001, "a": [2]}) == canonical_json({"a": [2], "b": 1.0})


def test_signature_roundtrip_and_forgery_rejected():
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    res = _result("encrypted=false")
    res.signature = sign_result(key, res)
    assert verify_result(pub, res)

    forged = res.model_copy(update={"status": "partial"})
    assert not verify_result(pub, forged)
    other = Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    assert not verify_result(other, res)


def test_audit_catalogue_covers_every_requirement():
    types = get_args(EventType)
    assert len(types) == len(set(types))
    for requirement, events in AUDIT_COVERAGE.items():
        assert events, requirement
        assert set(events) <= set(types), (requirement, set(events) - set(types))
