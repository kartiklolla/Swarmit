# P2 Orchestrator: handoff log

This is the running log for Part 2 (owner: Sarthak). **A new session starts here**: read this file, then
`docs/PLAN.md` §§4–7 and §10. Work stays inside `code/src/swarm/orchestrator/` and `code/test/orchestrator/`.

**How we work:** one section at a time. Claude writes the code and tests and runs pytest, then explains what
was built. Sarthak acknowledges, then Claude commits locally (`P2 §N: …`, no push) with this file updated.

Run the tests: `.venv/bin/python -m pytest -q` (venv at the repo root, gitignored; to recreate it:
`python3 -m venv .venv && .venv/bin/pip install -r code/requirements.txt`).

---

## Status

| # | Section | Status |
|---|---|---|
| 0 | Setup, this file, fakes (`code/test/orchestrator/p2_fakes.py`, `conftest.py`) | ✅ committed `d12d001` |
| 1 | Models + LLM client (`models.py`, `llm.py`) | 🟡 written + tested, **not committed** (awaiting Sarthak's read-through) |
| 2 | Intake (`vocab.py`, `intake.py`), paraphrase test | 🟡 written + tested, not committed |
| 3 | Planner (`planner.py`): LLM proposal, validation, backward chaining, gaps, fallback, plan cache | 🟡 written + tested, not committed |
| 4 | Swarm core (`deps.py`, `blackboard.py`, `swarm.py`, `orchestrator.py`) | 🟡 written + tested, not committed |
| 5 | Recovery ladder, human gates (default deny), runtime recruitment (D6), dirty re-run | 🟡 written + tested, not committed |
| 6 | Challenge post-stage + consolidator (`consolidator.py`) | 🟡 written + tested, not committed |
| 7 | Review, child swarm, dissolution, decision hash, full demo-1 flow | 🟡 written + tested, not committed |
| 8 | (only if time) unvalidated LLM narrative; external access-escalation hook | ☐ not started |

Sections 1–7 were built in one go while Sarthak was away (Sarthak asked for that). 90 tests pass, stable over
repeated runs. **Before anything else, Sarthak reads the explanation and approves; then commit** (one
commit for 1–7, or split by file if preferred).

**P2 "done when" (PLAN §11.2)**: each gets a `test_done_*` test, so `pytest -k done` lists them:
1. demo-1-shaped flow reaches DISSOLVED (§7) · 2. an upgrade waits and is denied on timeout (§5) ·
3. an unknown need becomes a gap (§3) · 4. the same objective twice gives the same plan (§3) ·
5. paraphrase test (§2/§3)

## Target layout

```
orchestrator/
  deps.py          OrchestratorDeps (what we're plugged into) + OrchestratorConfig (limits, timeouts)
  models.py        ObjectiveSpec, Plan, PlanNode, NodeState, SwarmState (+ transition table), RiskInsight
  llm.py           LLMClient (OpenAI-compatible, httpx, temp 0, file cache), MockLLM, LLMUnavailable
  vocab.py         requested-output keywords, output → required types, constants (caps, thresholds)
  intake.py        objective text → ObjectiveSpec (+ tokenized text)
  planner.py       Planner: LLM proposal → validate → backward chain → gaps; plan cache by spec hash
  blackboard.py    typed multiset of artifacts + claims, deterministic order
  swarm.py         one investigation run: states, ready-queue, attempt loop, recovery, recruitment
  consolidator.py  contradictions, insight template, confidence, insight hash
  orchestrator.py  Orchestrator(deps): investigate / answer / review / get / wait; dissolve; child swarm
```

## Decisions so far (and why)

- **No key and no cached response → deterministic fallback planner** (confirmed with Sarthak). The same
  validation code runs with an empty LLM proposal; `plan_proposed.source = "fallback"`. This covers the PS
  requirement for a "local or fallback demonstration path" and the judges' offline sandbox.
- **Dependencies are injected** through an `OrchestratorDeps` dataclass (marketplace, audit, host, gateway,
  llm, `cards(agent_id) -> AgentCard`, `entity_index`, optional `tokenize`, optional `seal_vault`, config).
  The Protocols have no way to get a card for a chosen listing, no entity lookup and no vault seal, so we
  inject these instead of changing contracts.py. app.py wires the real ones at integration.
- **The host opens the grant** (it owns the pipe, v1 D3). P2 never calls `gateway.open_grant`. P2 only calls
  `gateway.served`, `gateway.violations` and `gateway.revoke_all`.
- **Pass rule (P2-side):** no violations, q ≥ 0.7 and f = 1 (latency within SLA). Anything else goes to
  `marketplace.on_failure`.
- **`on_failure` history entries** are dicts `{listing, grade, violations, event}`, where `event` is one of
  `attempt | crash | upgrade_declined | upgrade_approved`. The current failed attempt is appended *before*
  the call. The fake ladder in `p2_fakes.FakeMarketplace.on_failure` is the executable spec of what we
  expect from P1.
- **Decision hash** covers the plan and each capability's chosen-listing chain, never scores. Scores change
  at settle, so including them would break demo 1b ("same objective → same hash").
- **Determinism:** IDs are derived (`task_id = {inv}:{capability}`, `attempt_id = {task_id}#{n}`); the
  blackboard returns artifacts sorted by producer, not by completion time; the time window is computed
  against a fixed as-of date (no wall clock).
- **Wildcard consumes** (`risk.analyze` consumes `*_findings`) are optional inputs. They are never expanded
  during backward chaining, so FourthParty is not planned up front. It is recruited only when `vendor_ref`
  appears at runtime. A node still *waits* for every planned producer whose type matches its wildcard.
- **Fakes** live in `p2_fakes.py`, not conftest, so tests can import helpers. conftest adds the folder to
  `sys.path`. The `p2_` prefix avoids module-name clashes with other parts' tests. The fake world uses
  vendor IDs V-07 Cobalt Data Services, V-12 PrintNest and V-19 Cobalt Logistics (noise). Those IDs are
  ours; P4's real data may differ, which is why the entity index is injected.

## Cross-team items to raise (P2 assumes these; confirm at integration)

- **P1 Marketplace**
  - `select(capability, ctx)` ctx keys P2 sends: `investigation_id`, `min_level`, `domain`,
    `budget_left`, `producers` (agent IDs that produced claims, for maker-checker on Challenge),
    `exclude_agents`.
  - `on_failure` history shape (above). Who calls `quarantine`? We assume the marketplace does, inside
    `on_failure`/strike handling; P2 never calls it.
  - Proposal (additive, shared PR): `Marketplace.card(agent_id) -> AgentCard`, to replace the injected
    `cards`.
  - Settle outcomes P2 sends: `{task_id, attempt_id, listing, capability, r, grade, claim_ids, blamed}`.
- **P3 Agents**
  - The host opens the grant.
  - Contradiction detection groups claims by `(subject, predicate)`, so agents must share a predicate
    vocabulary: `encrypted_in_transit`, `breach_notice_timely`, `subcontractor`, `feeds_data`,
    `holds_data_types`, `records_held`, `exposure_path`, `taxonomy_class`.
  - `vendor_ref` artifact: `{vendor_id, name, source_evidence}`.
  - Claim IDs must be unique within an investigation (our fakes use `{capability}:{n}`); the blackboard keys
    claims by ID and `derived_from` refers to them.
  - Challenge output: artifact `verdicts: [{claim_id, verdict: supported|refuted|unsupported, reason}]`;
    its input is `inputs["claims"]` (claims as dicts).
- **P4 Gateway/Data**
  - An entity alias index (lowercased alias → entity ID) built from `data/`.
  - Tokenizer signature `tokenize(text, root_investigation_id) -> str`, plus a vault seal hook.
  - `gateway.llm` should reuse P2's `LLMClient` (one cache, one key holder).

## P4 has merged (pulled 2026-12-05): what their real data means for us

Nothing in P4's push touches our folders or contracts.py. Things to wire or adjust at integration:
- **Tokenizer argument order:** P4 has `gateway.tokenize(investigation_id, text)`; we call
  `tokenize(text, root_id)`. In app.py: `tokenize=lambda text, root: gw.tokenize(root, text)`,
  `seal_vault=gw.seal`.
- **Entity index:** build it from `data/evidence/entities.jsonl` (`fields.name` + `fields.aliases`, lowercased → `id`).
  Real IDs: Cobalt Data Services = `V-07`; PrintNest = `FP-01` (our fakes use V-12, which doesn't matter).
- **Capabilities:** `data/registry/capabilities.yaml` matches §10.1, except that `risk.analyze` consumes an explicit list
  (`dependency_graph, contract_findings, transfer_findings, assessment_findings`), not `*_findings`. The planner
  and the ready-queue handle both. With the real list, RiskAnalysis no longer waits for Policy.
- **Agent IDs** are lowercase-kebab (`contract-reader`, `transferlog-k`); only our fakes use other names.
- PLAN §10.2 gained a `changes.search` tool (P3/P4 concern, not ours).

## More decisions made while building 1–7

- **Months are 365/12 days**, so "12 months" and "last year" give the same window and the same spec. (They
  didn't at first; the paraphrase test caught it.)
- **Runtime recruitment rule (D6):** when an agent posts an artifact type that *no current node consumes*,
  every registered capability that consumes that type **and whose other inputs are already available** is
  recruited (`need_detected`). This recruits FourthParty for `vendor_ref` but does not drag in Policy just
  because ContractReader posted `contract_findings` in demo 2. Caps: depth ≤ 3, nodes ≤ 12.
- **Dirty re-run:** if a new node later produces something a finished node consumes, that node re-runs once.
- **AWAITING_HUMAN** is entered only when every live task is waiting on a human. It is re-checked whenever a
  request opens or is answered, and whenever any task finishes.
- **Violations ⇒ the result is discarded** (its claims and artifacts never reach the blackboard) and r = 0.
  No upgrade is offered; that's the marketplace ladder's job, and our fake mirrors it.
- **The audit only ever sees tokenized text** (`investigate` tokenizes before the first event; intake
  extracts entities from the raw text in memory).
- **Final review has no timeout** (humans decide; nothing defaults to approve). Upgrade gates use
  `approval_timeout_s` (default 120 s) and default to deny.
- **Fallback = LLM plan for every demo:** with no LLM, the planner produces exactly the same capability sets
  for demos 1–4 (tested), so the offline sandbox shows the same swarms.
- `review(..., rejected_claims=[...])` is an *extra optional* parameter on top of the Protocol, so blame can
  be applied. It returns the child investigation ID on "further".

## Gotchas

- `pytest.ini` uses `--import-mode=importlib`: test modules can't import siblings unless the folder is on
  `sys.path` (conftest does that).
- asyncio_mode = auto, so `async def test_*` just works.

## Next step

1. Sarthak reviews sections 1–7 (explanation given in chat), then commit.
2. Optional section 8: an LLM narrative in the insight, labelled "unvalidated"; a hook so P4's
   `request_access` HumanRequests show up in `orchestrator.open_requests()` and are answered via `answer()`.
3. Integration (with the team): app.py builds `OrchestratorDeps` from the real P1/P3/P4 objects and calls
   `investigate / answer / review / get`. Check every item in "Cross-team items" against what they built.
