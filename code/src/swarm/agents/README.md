# Part 3: agents and agent host

What this folder gives the other parts, and what it needs from them. Plan references: `docs/PLAN.md` §10.3, §11.2.

## Files

| File | What it is |
|---|---|
| `host.py` | `SubprocessAgentHost` (production: one `python -I` child per attempt, JSON-RPC over stdio, 10 s kill, signature check, `agent_spawned`/`agent_killed` events). `InProcessAgentHost` (tests only, no isolation). |
| `runner.py` | Code that runs inside the child: generates the Ed25519 key, runs the agent, signs the result. The protocol is in its docstring. |
| `base.py` | `BaseAgent`: tool calls, level knobs, claims with exact-quote citations, L3 LLM extraction with grounding check. |
| `registry.py` | `REGISTRY` (agent_id → code), `code_hash()`, `describe_agents()` (card fields for P4). |
| `taxonomy.py` `kg.py` `contract_reader.py` `transfer_log.py` `assessment_reader.py` `fourth_party.py` `policy.py` `risk_analysis.py` `challenge.py` `exposure.py` | The 12 agents. |
| `testing.py` | Misbehaving agents (hang, crash, chatty, env probe) used by the host tests only. |

## For P2 (orchestrator)

- `await host.run(card, env, gateway) -> AgentResult`. The host opens the grant itself (`gateway.open_grant`).
- Failures are **exceptions**, not results:
  - `AgentKilled`: the agent hung past `kill_after_s` (default 10 s).
  - `AgentCrashed`: the agent raised an error, broke the protocol, or returned a bad signature.
  - `UnknownAgent`: a card-only agent was selected.

  All three subclass `AgentFailure`. Plan §6.3 says: retry once, then swap.
- `status == "failed"` means a gateway deny, a `BudgetAborted` (2×SLA) or `LLMUnavailable` stopped the agent.
  QuickCount returns `"partial"` after its grab is denied.
- `host.public_keys[attempt_id]` holds the child's public key, for `verify_result`.
- **What the agents read**:
  - `entity_set`: `[{"entity_id": "V-07", "type": "vendor" | "fourth_party", "name": "Cobalt Data Services"}]`.
    Please include `name`: Taxonomy, AssessmentReader and FourthParty search notices by name.
  - `objective_spec`: optional `data_types` (e.g. `["dob"]`, as named in the data) and `event_date`.
  - `scope`: `{"entity_ids", "time_window": [start, end]}`. `as_of` is the end of the window.
  - `vendor_ref`: pass ContractReader's output straight to FourthParty.
  - `claims`: all claim dicts of the run, for Challenge.
  - Policy also reads `transfer_findings` if given (for SEC-06).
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
- **The demo 1 notice conflict**: AssessmentReader and Policy each emit `breach_notice_compliant` for V-07, one `true`, one `false`.
  Challenge marks both as `contested`.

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
