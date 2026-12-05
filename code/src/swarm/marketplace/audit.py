"""Append-only, hash-chained audit ledger (PLAN §8 Audit, §10.4; v1 D11).

One chain per investigation. Each event's hash is
``sha256_hex(canonical_json(body) + prev_hash)`` where ``body`` is the immutable event body
``{seq, investigation_id, type, actor, payload}``; the first event links to ``GENESIS``. A single lock makes
the ledger the single writer even when several threads emit.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import get_args

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from swarm.contracts import Event, EventType, canonical_json, sha256_hex

GENESIS = "0" * 64
EVENT_TYPES: frozenset[str] = frozenset(get_args(EventType))
P1_EVENT_TYPES: frozenset[str] = frozenset({
    "candidates_considered", "candidate_rejected", "agent_selected", "result_graded", "recovery_decided",
    "score_changed", "agent_quarantined", "agent_reinstated", "audit_checkpoint",
})


def event_body(e: Event) -> dict:
    body = {"seq": e.seq, "investigation_id": e.investigation_id, "type": e.type, "actor": e.actor,
            "payload": e.payload}
    return body | {"ts": e.ts} if e.ts else body   # untimed events (older chains) hash as before


def event_hash(body: dict, prev_hash: str) -> str:
    return sha256_hex(canonical_json(body) + prev_hash.encode())


def verify_events(investigation_id: str, events: list[Event]) -> bool:
    """True when ``events`` form an unbroken chain for ``investigation_id`` starting at seq 0."""
    prev = GENESIS
    for i, e in enumerate(events):
        if (e.seq != i or e.investigation_id != investigation_id or e.prev_hash != prev
                or e.type not in EVENT_TYPES or e.hash != event_hash(event_body(e), prev)):
            return False
        prev = e.hash
    return True


class AuditLedger:
    """In-memory ledger satisfying ``swarm.contracts.Audit``, with checkpoints and optional signing."""

    def __init__(self, signer: Ed25519PrivateKey | None = None) -> None:
        self._lock = threading.Lock()
        self._chains: dict[str, list[Event]] = {}
        self._checkpoints: list[dict] = []
        self._signer = signer

    def emit(self, investigation_id: str, type: EventType, actor: str, payload: dict) -> Event:
        """Append an event and return a copy of it. Unknown event types raise ValueError."""
        if type not in EVENT_TYPES:
            raise ValueError(f"unknown event type {type!r}")
        frozen = json.loads(canonical_json(payload or {}))  # the stored payload is exactly what is hashed
        with self._lock:
            return self._append(investigation_id, type, actor, frozen).model_copy(deep=True)

    def _append(self, investigation_id: str, type: str, actor: str, payload: dict) -> Event:
        """Append under ``self._lock`` (the caller holds it)."""
        chain = self._chains.setdefault(investigation_id, [])
        prev = chain[-1].hash if chain else GENESIS
        body = {"seq": len(chain), "investigation_id": investigation_id, "type": type, "actor": actor,
                "payload": payload, "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds")}
        event = Event(**body, prev_hash=prev, hash=event_hash(body, prev))
        chain.append(event)
        return event

    def events(self, investigation_id: str, type: str | None = None) -> list[Event]:
        """Copies of the chain's events (optionally of one type), oldest first."""
        with self._lock:
            chain = list(self._chains.get(investigation_id, []))
        return [e.model_copy(deep=True) for e in chain if type is None or e.type == type]

    def investigations(self) -> list[str]:
        with self._lock:
            return sorted(self._chains)

    def head(self, investigation_id: str) -> str:
        """Hash of the latest event, or GENESIS for an empty chain."""
        with self._lock:
            chain = self._chains.get(investigation_id)
            return chain[-1].hash if chain else GENESIS

    def verify(self, investigation_id: str) -> bool:
        """Recompute every hash and link; any edited, removed or reordered event makes this False."""
        with self._lock:
            chain = list(self._chains.get(investigation_id, []))
        return verify_events(investigation_id, chain)

    def checkpoint(self, investigation_id: str, actor: str = "marketplace") -> dict:
        """Seal the chain head: emit ``audit_checkpoint`` and record an exportable checkpoint.

        Record shape: ``{"investigation_id", "seq", "head_hash", "events", "signature", "public_key"}`` where
        ``seq``/``head_hash`` identify the ``audit_checkpoint`` event itself and ``events`` is the chain length
        including it. ``signature`` (hex Ed25519 over the canonical record without signature fields) and
        ``public_key`` are empty strings when the ledger has no signer.
        """
        with self._lock:  # read the head and append the checkpoint in one step, so no event slips between
            chain = self._chains.get(investigation_id, [])
            covered = {"covers_seq": len(chain) - 1, "covers_hash": chain[-1].hash if chain else GENESIS}
            event = self._append(investigation_id, "audit_checkpoint", actor, covered)
        record = {"investigation_id": investigation_id, "seq": event.seq, "head_hash": event.hash,
                  "events": event.seq + 1}
        sig = pub = ""
        if self._signer is not None:
            sig = self._signer.sign(canonical_json(record)).hex()
            pub = self._signer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        record.update(signature=sig, public_key=pub)
        with self._lock:
            self._checkpoints.append(record)
        return dict(record)

    def verify_checkpoint(self, record: dict) -> bool:
        """True when the chain verifies and still contains the checkpointed head (and the signature holds)."""
        inv = record["investigation_id"]
        if not self.verify(inv):
            return False
        with self._lock:
            chain = self._chains.get(inv, [])
            if record["seq"] >= len(chain) or chain[record["seq"]].hash != record["head_hash"]:
                return False
        if record.get("signature"):
            body = {k: record[k] for k in ("investigation_id", "seq", "head_hash", "events")}
            try:
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(record["public_key"])).verify(
                    bytes.fromhex(record["signature"]), canonical_json(body))
            except (InvalidSignature, ValueError):
                return False
        return True

    def export_checkpoints(self, path: str | Path | None = None) -> list[dict]:
        """All checkpoint records so far; when ``path`` is given, also write them as JSON lines."""
        with self._lock:
            records = [dict(r) for r in self._checkpoints]
        if path is not None:
            Path(path).write_text("".join(canonical_json(r).decode() + "\n" for r in records), encoding="utf-8")
        return records
