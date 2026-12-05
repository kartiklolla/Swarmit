# Part 3: agents and agent host

What this folder gives the other parts, and what it needs from them. Plan references: `docs/PLAN.md` §10.3, §11.2.

## Files

| File | What it is |
|---|---|
| `host.py` | `SubprocessAgentHost` (production: one `python -I` child per attempt, JSON-RPC over stdio, 10 s kill, signature check, `agent_spawned`/`agent_killed` events). `InProcessAgentHost` (tests only, no isolation). |
| `runner.py` | Code that runs inside the child: generates the Ed25519 key, runs the agent, signs the result. The protocol is in its docstring. |
| `base.py` | `BaseAgent`: tool calls, level knobs, claims with exact-quote citations, L3 LLM extraction with grounding check. |
| `vocab.py` | When two claims contradict: `find_contradictions(claims)` (same shape as the consolidator's) and `OPPOSING` pairs. Challenge uses it. |
| `registry.py` | `REGISTRY` (agent_id → code), `code_hash()` (every `swarm` file the agent imports, transitively), `describe_agents()` (card fields for P4). |
| `taxonomy.py` `kg.py` `contract_reader.py` `transfer_log.py` `assessment_reader.py` `fourth_party.py` `policy.py` `risk_analysis.py` `challenge.py` `exposure.py` | The 12 agents. |
| `testing.py` | Misbehaving agents (hang, crash, chatty, env probe) used by the host tests only. |

## For P2 (orchestrator)

- `await host.run(card, env, gateway) -> AgentResult`. The host opens the grant itself (`gateway.open_grant`).
- Failures are **exceptions**, not results:
  - `AgentKilled`: the agent used more than `kill_after_s` (default 10 s) of its own time. Time spent waiting
    for the gateway or LLM does not count, and those calls run off the event loop. Interpreter start-up (until
    the child says hello) has its own limit, `startup_s` (default 30 s), so a cold start cannot kill an agent.
  - `AgentCrashed`: the agent raised an error, broke the protocol, or returned a bad signature.
  - `UnknownAgent`: a card-only agent was selected.

  All three subclass `AgentFailure`. Plan §6.3 says: retry once, then swap.
- `status == "failed"` means a gateway deny, a `BudgetAborted` (2×SLA) or `LLMUnavailable` stopped the agent.
  QuickCount returns `"partial"` after its grab is denied.
- `host.public_keys[attempt_id]` holds the child's public key, for `verify_result`.
- **What the agents read**:
  - `entity_set`: the orchestrator's `[{"entity_ids": ["V-07"]}]` works as is. Typed items
    `{"entity_id", "type", "name"}` also work. Names are optional: notices are matched by entity ID.
  - `objective_spec`: optional `data_types` and `event_date`. Without `data_types`, agents read them from the
    objective's wording ("date-of-birth" -> `dob`), so TransferLog-O can use the index in S4.
  - `scope`: `{"entity_ids", "time_window": [start, end]}`. `as_of` is the end of the window.
  - `vendor_ref`: pass ContractReader's output straight to FourthParty.
  - `claims`: all claim dicts of the run, for Challenge.
  - Policy consumes `transfer_findings` (P4 issue #7): SEC-06 is `met` only when the transfer logs show no
    unencrypted fields. Without logs it stays `open_question`, even if the vendor attests to encryption.
- **What the agents produce**:
  - `*_findings` are lists of claim dicts. Transfer findings also carry `feed_id`.
    FourthParty's list may also contain `{"subject", "open_question"}` rows, which are not claims.
  - `vendor_ref`: `[{"entity_id": "FP-01", "type": "fourth_party", "via": "V-07", "name", "evidence_id"}]`.
    This triggers FourthParty.
  - `dependency_graph`: `[{"roots", "nodes": [{id, type, status, name?, data_fields?}], "edges": [{src, dst, relation, status, ...}]}]`
  - `taxonomy_class`: `[{"code": "TX-OPS-TPR-BREACH", "path", "matched_terms", "claim_id"}]`
  - `hypotheses`: one row per path `{hypothesis_id: "H-FD-3", status: supported|refuted|partial|unconfirmed, data_types, unencrypted, severity, log_gaps, evidence_ids, claim_ids}`,
    plus `{"hypothesis_id": "overall", "severity", "most_likely"}`.
  - `verdicts`: `[{"claim_id", "verdict": upheld|contested|refuted|unsupported, "reason", "evidence_ids"}]`
  - `exposure_count`: `[{"vendor_id", "data_type", "customers", "feed_id", "live", "evidence_id", "claim_id"}]`
- **Policy results**: claims with predicate `policy:<ID>` (e.g. `policy:TPRM-04`) and value `met` | `breached` | `open_question`.
- **Demo 1 at L1 shows the full picture** (P4's issue): Policy applies all four rules at L1 (TPRM-04, TPRM-02,
  SEC-06 breached; TPRM-05 open question), AssessmentReader checks assurance at L1, and RiskAnalysis includes
  fourth parties at L1 (H-FP-01 partial). The L1 < L2 < L3 depth story is demo 2 (ContractReader).
- **Contradictions** (`vocab.py`, P4's issue): demo 1 has exactly two.
  - The notice conflict: AssessmentReader and Policy each emit `breach_notice_compliant` for V-07, one `true`,
    one `false`.
  - Encryption: AssessmentReader's `attests_encryption_in_transit` (yes, AS-07-Q25) vs TransferLog's
    `unencrypted_transfer` (address, dob). This is an `OPPOSING` pair.
  - Valued predicates are sets: `receives_field` name/dob/address, or `exposure_path` FD-1 refuted vs FD-3
    supported, are not contradictions. Only the same value with opposite polarity is.
  - Challenge marks the sides `contested` (the encryption attestation too: contested, not refuted, so it stays in
    the insight for the reviewer).
  - **P2**: `from swarm.agents.vocab import find_contradictions` in the consolidator gives the same answer.
- **ContractReader** gives one `subcontracting` finding per contract, with the strictest reading, citing every
  subcontracting clause (CT-07-S14 + CT-07-SCH3 = restricted).

## For P1 (marketplace / grading)

- **Every citation** points at a record served to that same attempt.
  - `snapshot_hash` equals the gateway's `snapshot_hash(record)`, i.e. `sha256(canonical_json(record))`.
  - `quote` is a literal substring of the served text.
- LLM claims whose quote isn't in the text are dropped before they leave the agent.
- ContractReader's coverage uses the capability's four items, so S2 gives 1/4 at L1, 2/4 at L2 and 4/4 at L3.
  The other capabilities use `coverage` as `capabilities.yaml` says.
- Claim IDs are deterministic: `"<agent_id>:<12 hex>"`. The same task gives the same claims.
- QuickCount's claims have no citations (G = 0), on top of its restricted_grab strike.

## For P4 (gateway, data, cards)

- `describe_agents()` returns each agent's capability, consumes, produces, tools and default knobs.
  `test_code_matches_p4_cards` keeps these equal to `data/registry/agents.yaml`.
- Card knobs override the code defaults, so `hops` comes from the card.
- **The agents rely on these wordings and fields in the data** (all present in the current data):

| Agent | Relies on |
|---|---|
| Taxonomy | node text `"Name: description"`, `fields.parent` |
| KG | graph `src, relation, dst, status`; entity `type, status, fields` |
| ContractReader | a subcontracting clause whose `entity_ids` names the fourth party; `Notices ... <email>` |
| TransferLog | `feed_id, vendor_id, fields, unencrypted_fields` |
| AssessmentReader | `Qnn: ...? Answer: Yes/No`; `issued <date>, valid for N months` / `valid to <date>`; `notified ... on <date>, within N hours of discovery` |
| Policy | `notify ... within N hours`; incident text `notice received ... <date>` and `retired` |
| RiskAnalysis | `FD-x to V-y` edges; change text mentioning `encrypt` or `decommission` |
| ExposureCalc | datashare `data_type, customers, feed_id` |
