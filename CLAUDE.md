# P1 Marketplace Contributor Guide

## Mission and scope

This repository builds a deterministic agent-swarm marketplace for synthetic
third-party incident investigations at fictional Harbor Bank. P1 owns the
marketplace decision engine and audit ledger.

Only edit these paths for P1 implementation:

- `code/src/swarm/marketplace/`
- `code/test/marketplace/`
- this `CLAUDE.md` only when its P1 guidance itself needs correction

Do **not** edit `code/src/swarm/contracts.py`, `code/requirements.txt`,
`data/`, `eval/`, `code/src/swarm/orchestrator/`,
`code/src/swarm/agents/`, `code/src/swarm/gateway/`, `app.py`, `Dockerfile`,
or `README.md`. The contracts are frozen; propose a separate shared-contract
PR if a change is genuinely required.

## Required reading

Treat these as the source of truth, in this order:

1. `docs/PLAN.md`, especially sections 5, 6, 10, and 11.2.
2. `code/src/swarm/contracts.py` (the binding interfaces and field names).
3. `docs/Data and FAQs/Challenge Overview.md` (the judge-facing data and
   audit expectations).

Where the plan conflicts with an older idea, the plan's `[brief]` direction
wins. Keep all behaviour deterministic; no random selection, wall-clock
scoring, network calls, or LLM calls in P1.

## P1 deliverables

Implement a concrete marketplace service satisfying `Marketplace` and an
audit ledger satisfying `Audit`. It must provide:

- A registry loader for capabilities, `AgentCard`s, level specs, and
  qualification seeds. Support in-memory construction for tests and YAML/JSON
  loading for the P4-owned data files when they arrive. Do not create or edit
  those data files.
- Eligibility filtering with a `Candidate` record for every listing, including
  a human-readable rejection reason: type compatibility, permission/data-class
  coverage, domain, health, quarantine, budget, maker-checker separation, and
  vendor cap.
- Selection at the lowest level meeting `ctx["minimum_level"]` (default L1),
  ranked by `round(100 * trust(agent) * competence(listing, capability))`,
  then lower level cost, then lexical `agent_id`. Return `chosen=None` for a
  capability gap. Emit the P1 selection events.
- Scoring and qualification state. Competence is per `(agent_id, level,
  capability)`; trust is per agent across all listings. Qualification seeds
  are labelled as such. On settlement update competence exactly once per
  outcome: `R_new = R_old + 0.3 * (r - R_old)`.
- Deterministic grading: schema `S`, grounding `G`, coverage `C`, timeliness
  `f`, then `q=S*G*C` and `r=q*f`. `f=1` at/below SLA, decreases linearly to
  `0.3` at `2*SLA`, and is `0` above `2*SLA` or for a gateway-aborted attempt.
  For non-countable work coverage is 1. Validate every citation against the
  evidence actually served to that attempt: matching evidence id, snapshot
  hash, and `quote_matches(quote, tokenized_text)`. Invalid or unserved
  citations must be detectable as fabricated-citation violations. Keep the
  output-type checks extensible through per-capability validators rather than
  hard-coding scenario answers.
- Trust strikes: multiply trust by 0.7 for `out_of_grant` or
  `fabricated_citation`, and by 0.3 for `restricted_grab`. A restricted grab
  discards the result. Quarantine an agent when trust is below 0.5; a
  quarantined agent is ineligible until a human reinstates it. Provide a local
  `reinstate` method in addition to the protocol's `quarantine` method.
- The recovery ladder in plan section 6.3. It returns a `RecoveryAction`; P2
  owns presenting and resolving human approvals. Trust strikes swap with no
  upgrade; quality failure (`q < .7`) or slow work asks for a one-level human
  approved upgrade; declined/no higher level/non-improving upgrade swaps;
  crash/hang retries once then swaps; no candidate gives a gap. Enforce the
  four-attempt cap from supplied history. Make the history/context shape
  explicit in docstrings and test it.
- `settle()` which applies deferred competence changes after challenge/review
  outcomes. A rejected claim sets `r=0` on the first wrong producer in its
  `derived_from` chain. Return score-change records and emit `score_changed`.
- A single-writer, thread-safe, append-only audit ledger. Hash each event from
  canonical JSON of its immutable event body plus the previous hash. Keep
  independent chains per investigation, expose `verify()`, and support
  exporting checkpoint records. Tampering with an event or its link must make
  verification fail. Emit P1 event names only from `EventType`:
  `candidates_considered`, `candidate_rejected`, `agent_selected`,
  `result_graded`, `recovery_decided`, `score_changed`,
  `agent_quarantined`, `agent_reinstated`, and `audit_checkpoint`.

## Integration contract

Use only the models and helpers in `swarm.contracts`; in particular use
`canonical_json`, `sha256_hex`, and `quote_matches`. P1 receives served
snapshot dictionaries from the gateway and violations from the gateway/or
its own citation validator. It must not access data tools, grants, agent
subprocesses, LLM credentials, or PII vaults. It must not assume P4 datasets
already exist.

Document the concrete `ctx`, recovery-history, seed, and settlement-outcome
dictionary shapes in the public P1 API. Prefer small modules such as
`registry.py`, `service.py`, `grading.py`, `recovery.py`, `audit.py`, and
`qualification.py`; keep `__init__.py` as a deliberate public API surface.

## Tests and acceptance criteria

Put all P1 tests under `code/test/marketplace/`, using fakes/inline fixtures
only. Run from the repository root:

```powershell
python -m pytest code/test/marketplace -q
python -m pytest -q
```

Tests must work offline and must include:

- all eligibility rejection reasons and deterministic tie breaks;
- the section 5.3 golden arithmetic (including QuickCount: seed R=.92,
  restricted strike, grade 0 -> R=.644, trust=.3, score 19);
- grading failures for malformed output, unserved/fabricated citation, quote
  mismatch, low coverage, and >2x-SLA work;
- every recovery-ladder branch and the four-attempt cap;
- quarantine/reinstatement and a selection that changes after scoring;
- audit hash-chain verification and tamper detection.

Use clear types, docstrings on public methods, and Python 3.12-compatible
standard-library code plus the already pinned dependencies. Do not add
dependencies or weaken/skip tests. Leave the worktree focused: no generated
files, secrets, caches, or unrelated formatting changes.
