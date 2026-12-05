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
| 0–7 | Setup, models, LLM, intake, planner, swarm, recovery, consolidator, review/dissolution | ✅ committed (`aaf1c63` … `ed37a77`) |
| 8 | P4 alignment + access escalation + unvalidated narrative + data loaders (`registry.py`) | ✅ committed |
| 9 | Fixes from the independent review (/code-review + 3 reviewer agents) | ✅ committed |
| 10 | Fixes from the second /code-review (4 commits) | ✅ committed |
| 11 | Follow-ups from the team's comments on #3 (P4) and #5 (P1) | ✅ merged (PR #9) |
| 12 | #11 contradictions, #13 consistency-check rerun, real-parts flow test | ✅ merged (PR #14, #15) |

The orchestrator part is feature-complete against PLAN §11.2. What remains is integration (app.py, with the team).
Tests: 460 in the whole repo (178 of them P2's), stable over repeated runs.

**P2 "done when" (PLAN §11.2)**: each gets a `test_done_*` test, so `pytest -k done` lists them:
1. demo-1-shaped flow reaches DISSOLVED (§7) · 2. an upgrade waits and is denied on timeout (§5) ·
3. an unknown need becomes a gap (§3) · 4. the same objective twice gives the same plan (§3) ·
5. paraphrase test (§2/§3)

## Target layout

```
orchestrator/
  deps.py          OrchestratorDeps (what we're plugged into) + OrchestratorConfig (limits, timeouts)
  registry.py      read-only loaders over P4's data/: entity index, capabilities, sources, settings, tokenizer adapter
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
- **Fakes and fixtures** live in `p2_fakes.py`; there is no conftest (see Section 11). Each test file adds its folder to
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
  - Contradictions use P3's Challenge rule (Section 12). Predicates are P3's real ones (`receives_field`,
    `unencrypted_transfer`, `attests_encryption_in_transit`, `breach_notice_compliant`, `subcontracting`,
    `exposure_path`, ...); opposing pairs live in `vocab.OPPOSING_PREDICATES`.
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

## Section 12: issues #11 and #13, and the real-parts test (2026-12-06)

- **#11, contradictions** (`consolidator.find_contradictions`), the same rule as P3's Challenge agent, so the
  report and the verdicts agree:
  - Yes/no claims (value yes/no/true/false, or none) on the same (subject, predicate) conflict when the answers differ.
  - Claims with any other value are separate statements (`receives_field` name / dob / address), so they
    conflict only on opposite polarity for the *same* value.
  - `vocab.OPPOSING_PREDICATES` pairs predicates that contradict each other: `attests_encryption_in_transit`
    (yes) vs `unencrypted_transfer` on the same subject. Reported as predicate `"A vs B"`.
  - Real demo 1: 5 contradictions (4 bogus, the encryption one missing) → exactly 2; confidence 0.696 → 0.812.
  - The fakes now use P3's real predicates for the demo-1 claims.
  - P3 has the same rule in `swarm.agents.vocab` (Challenge uses it) and now marks a contradicted attestation
    `contested`, not `refuted`, so it stays in the insight as a contradiction. We keep our own copy (no runtime
    import of P3's code); `test_real_parts.test_p2_and_p3_contradiction_rules_agree` keeps the two identical.
- **#13, demo 1b moved the scores.** We chose option 1: `investigate(..., consistency_check=True)`. The run,
  review and audit are unchanged, but `settle()` is not called; `swarm_dissolved` has `score_changes: []` and
  `settlement: "skipped: consistency check"`. No P1 change needed. Trust strikes still apply (P1 does them in
  `on_failure`). Option 3 (run 1b last) would break 1b's same-hash check, because O outranks K after demo 4.
- **`test_real_parts.py`** (P1's suggestion on #5): our orchestrator plus P1's real marketplace and ledger,
  P3's real agents (`InProcessAgentHost`) and P4's real gateway and data, no LLM. It checks #11 on real output,
  §5.3's numbers for the demo script with 1b as a consistency check, and that each demo dissolves with a
  verified audit chain. ~1 s.

## Section 11: follow-ups from the team's issue comments (2026-12-05)

- **#3, P4's comment: agents must not write their own grant or read other agents' evidence.**
  - `SwarmGateway` (what P2 hands the host) now has only `open_grant`, `call`, `llm`, `request_access`.
    `served` and `violations` are gone; P2 reads them from the real gateway itself when grading.
  - `open_grant` only accepts the exact envelope and card P2 issued, while that attempt is running. It opens the
    grant from P2's own copy, and gives the same grant back if asked twice.
  - `call` / `llm` / `request_access` only accept a grant opened through the wrapper, while its attempt is
    running. When the attempt ends (result, crash or safety kill) its grant stops working here.
  - Refusals raise `contracts.Denied`, as P4's gateway does, so the host treats them as an ordinary denial.
  - The host (P3) still opens the grant (decision unchanged). Keeping `open_grant` away from the agent code
    *inside* the host, and filling in the grant ID for it, is P3's job (v1 D3).
- **#5, P1's follow-up:**
  - Validator violations arrive with `agent_id=""` (grade() doesn't know the agent). `_violations` fills in the
    attempt's agent and attempt ID before history, outcomes and `on_failure` see them.
  - `conftest.py` is gone. With `--import-mode=importlib`, a conftest under `code/` registers the repo's `code/`
    folder as a package called `code`. That hides the stdlib `code` module pdb needs, so a direct
    `pytest code/test/orchestrator` run crashed on Python 3.13 (Windows). The fixtures are now in `p2_fakes.py`
    and each test file imports them. A test guards against a conftest coming back.
  - app.py wiring: `registry.py`'s docstring now shows P1's version (`cards=market.card`,
    `checkpoint=ledger.checkpoint`, one `AuditLedger` shared by P1, P2 and P4).
  - Not done yet: P1's optional "real marketplace in one flow test". `p1/marketplace` isn't on the remote, so
    there's nothing to import. Add it once P1 merges.
- **Fakes:** `FakeHost` records `world.handed[attempt_id] = (gateway, card)`. `open_grant(env, world)` and
  `ask_access(env, world, resource, reason)` do what a real host does, so scripts no longer invent grant IDs.

## Section 10: second /code-review fixes

- **LLM:**
  - Any planner LLM error falls back (not just LLMUnavailable).
  - LLMClient treats a broken cassette as a miss, turns null content into LLMUnavailable, and writes cassettes
    atomically.
  - Only LLM plans (or fallback plans when no LLM is configured) are cached, so an outage doesn't pin a
    reduced plan.
- **Intake:**
  - More number words.
  - Unknown counts (few/several) and 0 keep the default window, so a window is never inverted.
  - Aliases use `(?<!\w)…(?!\w)` so names ending in punctuation match.
- **Report:** agent coverage values are coerced; superseded answers are excluded from confidence and evidence gaps.
- **Re-runs:**
  - The earlier answer stays until the re-run succeeds; a failed re-run keeps it (node stays DONE, reason says
    so, `capability_gap` with `stage: rerun, kept_previous: true`).
  - A node running when new input arrives is accepted first, then re-run.
- **Halt:** a closing swarm starts no new attempts.
- **API:** `answer()` on the final-review ID raises ReviewError ("use review()"), not KeyError.
- **After P4's issue-#3 fix (rebased onto it):**
  - P4 keys tokens by `scope.root_investigation_id`, and `seal(id)` seals the root's vault, so P2 now seals
    *only* the root, once the whole family is done (sealing a child's own ID would have closed the root early).
  - The real-gateway test checks escalation carry-over through public calls only (no private fields).

## Section 9: review fixes (2026-12-05)

The review was /code-review plus three independent agents (plan conformance, async correctness, P2↔P4
integration). Every finding is fixed in P2 or handed to the owning part. Tests: `test_hardening.py`, one per finding.

**Cross-team issues raised on GitHub** (self-contained, written for each owner's Claude):
#3 P4 (changes.search window, root PII salt via `scope.root_investigation_id`, access escalation carry-over),
#4 P3 (grants via the wrapper, failed-vs-crash, claim vocabulary, artifact shapes),
#5 P1 (select ctx, grade reasons, `Grade.violations` contracts PR, on_failure ladder, settle, card lookup).
P2 promised those issues the following, and all of it is now done: unique IDs, `root_investigation_id` in scope,
every vendor ID in scope for discovery questions, a longer L3 safety kill, and merging of `Grade.violations`.

What changed in P2:
- **Demo blockers:**
  - Discovery questions ("any other vendor") scope every vendor (`deps.discovery_entities`, from
    `registry.load_vendor_ids()`); the spec, and so the cache key, is unchanged.
  - An attempt that fetched evidence and then raised (e.g. a 2×SLA abort) is graded as `failed`, not treated
    as a crash, so the ladder offers an upgrade.
  - Windows follow P4's convention, `[as_of − N, as_of − 1]`.
- **Governance:**
  - A second `review()` is refused (flag set before any await); `dissolve()` is idempotent.
  - `review(..., insight_hash=)` binds the approval to the hash the reviewer saw.
  - Approvals (upgrade/access) can't come from the requester; `config.approvers` restricts who may approve. Denying is always allowed.
  - Agents get a `SwarmGateway` exposing only open_grant/call/llm/request_access (served/violations removed in §11).
  - The final review must go through `review()`.
- **Access escalation:**
  - A duplicate request ID is one request.
  - A request that races dissolution is denied and never logged after `swarm_dissolved`.
- **HALTED is a teardown:**
  - The swarm cancels running tasks, denies requests, revokes, settles (verdict "halted"), seals and emits
    `swarm_dissolved` → DISSOLVED. It stays HALTED only if grants can't be revoked or teardown itself fails.
  - `wait()` treats HALTED as finished only once teardown has finished.
  - The root vault is sealed when the root *and all its children* are finished (`family_done`).
- **Audit:** `verify()` runs after `swarm_dissolved` (so it covers the last event) and the result is in `get()["audit_verified"]`; an optional `deps.checkpoint` hook is called for P1's checkpoint.
- **Robustness:**
  - Malformed challenge verdicts are ignored; junk LLM output (non-dict) falls back; narrative facts are built
    inside the try.
  - A CancelledError from the host is a crash, unless the swarm itself is cancelling.
  - Failed-status results score r = 0.
  - An upgrade re-offered after a decline becomes a gap (no approval loop).
  - Answers at the timeout boundary are no longer lost (`asyncio.wait` instead of `wait_for`).
- **Consistency:**
  - The insight hash no longer depends on completion order (outcomes, swarm list and gaps are sorted).
  - `AWAITING_HUMAN` is re-checked right after tasks start.
  - Investigation IDs are `INV-<uuid12>`.
  - LLM prompts go through `AliasingLLM` (vault tokens → `<TYPE_n>`), so recorded cassettes replay across runs.
  - LLM calls run in a thread (`asyncio.to_thread`), so they never block other swarms.
- **Plan gaps:**
  - Intake = rules ∪ LLM (closed list), so a partial rule match no longer drops outputs.
  - Plans from a *default* output are never cached.
  - Hypotheses are kept only if their `supporting_claims` survived Challenge (otherwise listed as
    unsupported); those without `supporting_claims` are kept and marked `backed_by: None`.
  - `Plan.goal_type` is set.
- **Dirty re-run:** a consumer that is *running* when new input arrives re-runs when it finishes. Re-runs reset the
  history, and earlier outcomes are marked `superseded` for P1.
- **Fakes:** cards use `third_party_risk`, and the fake marketplace filters on `ctx["domain"]`.

**Known limitations (not fixed, on purpose):**
- `select` ctx (`producers`, `budget_left`) is computed at select time, so under a tight budget the choice could
  depend on agent latency.
- Intake doesn't parse "since last March"-style windows (the default is 90 days).
- `test_p4_data.py` uses P4's real Gateway and reads its private `_grants`. It is an integration test, so it will
  break if P4 renames that.
- The fake `World.last_gateway` is shared across concurrent agents (fine for the current scripts).

## Section 8 (what it added, and why)

- **Fixes found by reading P4's data:** default `domain` is now `third_party_risk` (P1's domain filter would have
  rejected every agent with our old `third_party`); default as-of is `2026-02-12` (scenarios.yaml); the envelope's
  `scope.time_window` is now `[start, end]`, which P4's gateway indexes (a dict would crash the first tool call).
  A test pins our defaults to P4's files, so drift shows up as a failing test.
- **Access escalation:** agents get a `SwarmGateway` wrapper instead of the bare gateway. All calls pass through,
  but `request_access` also opens an `access_escalation` HumanRequest on the swarm (audited). `answer()` routes the
  decision; no answer in time = deny; then we call P4's `gateway.resolve_access(request_id, approved)`. Requests still
  open at dissolution are denied (and logged) *before* `swarm_dissolved`. The agent is not blocked by this; asking is
  not a strike. `open_access_request` is thread-safe (`call_soon_threadsafe`) in case P3 calls the gateway from a
  worker thread.
- **Narrative:** after the template insight is built, the LLM may write ≤120 words from the template's own fields,
  labelled "unvalidated". It is inside the insight hash, so the reviewer approves exactly what they saw. Any LLM
  failure leaves it `None`. `OrchestratorConfig.narrative=False` turns it off.
- **Vault sealing:** P4's tokens are salted per investigation ID and we tokenize the objective under the *root*
  ID. At dissolution we seal this swarm's own ID, plus the root, unless a child swarm is still using it.
- **`registry.py`** gives app.py one-liners: `load_entity_index()` (names + aliases + IDs, ambiguous aliases
  dropped), `load_capabilities()`, `load_sources()` (planner prompt: tool, source, data class, args, no contents),
  `load_settings()` (as_of, domain, demo users, scenario objectives), `p4_tokenizer(gateway)`.
- **Producer choice tie-break:** fewest missing inputs, then fewest non-intake inputs, then ID. This keeps
  FourthParty out of the up-front plan on the real catalogue too (it no longer relies on alphabetical luck).
- Tests against the real data: our defaults match P4's files, real entity IDs, the scenario objectives are the
  demo objectives, the real-catalogue plans (LLM and fallback), demo 1 on the real catalogue, a full wired run on
  P4's **real Gateway** (tokenizer, grant from our envelope, escalation round trip, revoke, seal), and a guard that
  no orchestrator file reads `eval/expected_outcomes.yaml`.
- Fakes now report `served()` in P4's real shape: `[{tool, args, simulated_ms, total_in_scope, snapshots: [{evidence_id, snapshot_hash, text}]}]`.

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
  `sys.path` (each test file does that in its first lines; there is no conftest).
- asyncio_mode = auto, so `async def test_*` just works.

## Next step (updated)

1. Integration (team): app.py wiring as in `registry.py`'s docstring (`test_real_parts.wire()` is a working copy).
   The demo script must pass `consistency_check=True` for demo 1b.
2. #10 (P4): once the gateway gets an LLM, add the contract-reader L3 check (85 → 90) to `test_real_parts.py`.

## Old next-step notes

1. Sarthak reviews sections 1–7 (explanation given in chat), then commit.
2. Optional section 8: an LLM narrative in the insight, labelled "unvalidated"; a hook so P4's
   `request_access` HumanRequests show up in `orchestrator.open_requests()` and are answered via `answer()`.
3. Integration (with the team): app.py builds `OrchestratorDeps` from the real P1/P3/P4 objects and calls
   `investigate / answer / review / get`. Check every item in "Cross-team items" against what they built.
