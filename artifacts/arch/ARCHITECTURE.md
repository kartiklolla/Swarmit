# Architecture: Harbor Bank Agent Swarm Marketplace

Team T41 · UC09 Agent Swarm Marketplace

![Architecture diagram](architecture.png)

The diagram source is [`architecture.excalidraw`](architecture.excalidraw). To edit it, open it at
[excalidraw.com](https://excalidraw.com) (menu → Open), then export it as PNG over `architecture.png`.

### How to read the diagram

The numbers follow one investigation (§3 below):

| Step | Where | What happens |
|---|---|---|
| 1–2 | P2 Intake, Planner | The requester's objective is masked and parsed; the planner asks the LLM for capability IDs (dashed **plan** arrow) and type-checks them |
| 3 | P1 Rank, recruit | P2 calls **select**; P1 filters every listing and picks the top-scored one |
| 4–5 | P2 Swarm manager ↔ P3 | P2 sends a **TaskEnvelope** to the agent host and gets an **AgentResult** back; new artifact types recruit more agents. Every agent call goes through the **P4 gateway** to the data, and L3 agents reach the LLM only through it |
| 6 | P1 Grade, Recover | P2 calls **grade** after each result and **on failure** when it fails; upgrades and access requests go to the **human gates** |
| 7 | P2 Consolidator | Builds the **insight** from validated claims |
| 8 | Human review | A reviewer who is not the requester approves, rejects, or asks for more. **Further** also starts a linked child swarm back in P2. Any decision closes this swarm |
| 9 | Dissolve → P1 Settle | Grants are revoked, the audit chain is sealed (the PII vault once the whole family of swarms is done), and P1 **settles** scores once from the outcomes. The new scores are what step 3 ranks by in the *next* investigation |

Every part writes **events** to the audit ledger, which the UI/API reads.

## 1. What the system does

A bank analyst types an investigation request about a vendor incident, for example: *"Cobalt Data Services reported
a security incident on 3 Feb. What is our exposure, did Cobalt meet its obligations, and are our controls
adequate?"* The system forms a temporary **swarm** of specialist agents, runs them against synthetic Harbor Bank
data, and returns a cited risk insight. A human reviews it, and then the swarm dissolves.

Three components each make one kind of decision, and none of them makes another's:

| Question | Decided by | How |
|---|---|---|
| *Which capabilities* does this objective need? | **Orchestrator** (P2) | An LLM proposes capability IDs from a closed list; code type-checks the plan and fills prerequisites |
| *Which agent* supplies each capability? | **Marketplace** (P1) | Deterministic filters and a score; no randomness |
| *Is this data access allowed?* | **Gateway** (P4) | Grants and attribute checks on every single call |

Everything they do is written to one tamper-evident **audit ledger**.

## 2. Components

### P2 Orchestrator (`code/src/swarm/orchestrator/`)
- **Intake**: tokenizes PII in the prompt, looks up entities deterministically and builds an `ObjectiveSpec`
  (objective type, entity IDs, time window, requested outputs).
- **Planner**: the LLM proposes capability IDs, then code validates them. It back-chains through each
  capability's `consumes`/`produces` types to fill in prerequisites. A required type that no eligible capability
  provides becomes a **capability gap**; the planner never substitutes a "closest match". Plans are cached by
  the hash of the `ObjectiveSpec`, so two wordings of the same question get the same plan. Without an LLM key or
  cached response, a deterministic fallback planner runs the same validation.
- **Swarm manager**: a ready-queue over a typed blackboard. When an agent posts a new artifact type (for
  example `vendor_ref` naming the fourth party PrintNest), a capability that consumes it is recruited at runtime.
  It also runs the human approval gates (AWAITING_HUMAN, default deny on timeout).
- **Consolidator**: builds the insight from a template over validated claims, listing contradictions, gaps and
  open questions, and computes the **decision hash**.
- **Review and dissolve**: approve, reject or investigate further (a linked child swarm). On dissolution it
  revokes all grants, seals the PII vault, settles scores and seals the audit chain.

### P1 Marketplace (`code/src/swarm/marketplace/`)
| Module | Job |
|---|---|
| `registry.py` | Loads capabilities, agent cards, levels, access policy and qualification seeds from `data/registry/*.yaml`, or from in-memory objects in tests |
| `selection.py` | Eligibility filters and ranking. Every listing gets a `Candidate` record; rejected ones carry a readable reason ("Health is down.", "Needs restricted-privileged data, which is never granted to a swarm.") |
| `scoring.py` | Trust `T` per agent, competence `R` per (agent, level, capability), score, strikes, quarantine |
| `grading.py` | Deterministic grading: schema `S`, grounding `G`, coverage `C`, timeliness `f` |
| `recovery.py` | The recovery ladder: retry, human-approved upgrade, swap, gap |
| `qualification.py` | Turns qualification-task grades into labelled seed competence values |
| `service.py` | `MarketplaceService`: `select`, `grade`, `on_failure`, `settle`, `quarantine`, `reinstate`, `card` |
| `audit.py` | `AuditLedger`: the hash-chained event log shared by all four parts |

### P3 Agent host and agents (`code/src/swarm/agents/`)
- Each attempt runs as its own `python -I` subprocess, with a minimal environment and no keys, paths or database
  handles. It talks JSON-RPC over stdio.
- The host kills an agent after 10 s of its own time; time waiting on the gateway or LLM does not count.
- Each attempt generates an Ed25519 key and signs its result; the host verifies the signature.
- 12 runnable agents (Taxonomy, KG, ContractReader, TransferLog-K, TransferLog-O, AssessmentReader, FourthParty,
  Policy, RiskAnalysis, Challenge, ExposureCalc, QuickCount), plus 3 card-only decoys the marketplace must reject
  (LegalCounsel, CardVendor Analyst, PolicyWatch).
- **Levels**: L1 is basic deterministic, L2 is deeper deterministic (more sources, hops, self-checks), L3 uses
  the LLM through the gateway.
- Every claim cites `evidence_id`, the snapshot hash and an exact quote from the served text.

### P4 Gateway and data (`code/src/swarm/gateway/`, `data/`)
- **Grant** = agent card ∩ access policy ∩ investigation scope, bound to the calling pipe.
- Attribute-based checks on **every** tool call. Restricted classes (customer PII, legal-privileged notes) are
  denied. Grabbing them is a severe trust strike; asking through `request_access` escalates to a human instead.
- PII is replaced by stable HMAC tokens; the vault stays inside the system and is sealed at the close.
- Every served record is snapshotted as `{evidence_id, snapshot_hash, tokenized text}`; grading checks
  citations against these snapshots.
- Latency is **simulated** per call from `tools.yaml` (base + per record), so timing is deterministic. Work past
  2 × SLA is aborted.
- The **LLM proxy** holds the API key, sends only tokenized text and meters cost.
- `data/` holds the synthetic dataset: `evidence/*.jsonl` and `registry/*.yaml`. `data/check.py` verifies the
  required story elements and foreign keys.

## 3. One investigation, end to end

![Data flow](DataFlow.png)

1. **Intake.** The objective becomes an `ObjectiveSpec`; PII is tokenized.
2. **Plan.** The planner proposes and validates capabilities; unmet types become gaps.
3. **Recruit.** For each capability, `marketplace.select(capability, ctx)` filters every listing, ranks the
   eligible ones and returns a `DecisionRecord` (chosen listing plus every candidate and its reason).
4. **Execute.** `host.run(card, envelope)` starts the agent. The agent's tool calls go through the gateway,
   which checks, snapshots and times each one.
5. **Adapt.** New artifact types recruit new capabilities (demo 1: the contract names PrintNest, so FourthParty
   joins). Caps: depth ≤ 3, nodes ≤ 12.
6. **Grade and recover.** After each result, `marketplace.grade(result, served)` scores it. On failure,
   `marketplace.on_failure(history)` returns the next `RecoveryAction`. Upgrades wait for a human.
7. **Consolidate.** Challenge checks the claims; the consolidator builds the insight and decision hash.
8. **Review.** A reviewer who is not the requester approves, rejects or asks for more.
9. **Dissolve.** Grants are revoked, the vault is sealed, `marketplace.settle(outcomes)` updates competence
   once per attempt, and the audit chain gets a checkpoint.

Swarm states: `FORMING → ACTIVE → CONSOLIDATING → IN_REVIEW → DISSOLVED`, plus `AWAITING_HUMAN` and `HALTED`.

## 4. Selection, grading and scoring

**Eligibility.** A listing is rejected, with a logged reason, for any of: incompatible input/output types,
uncovered data class, wrong domain, health down, quarantined, over budget, maker-checker (Challenge may not
review its own claims), or vendor cap.

**Ranking.**

```
score(listing, capability) = round_half_up(100 × T(agent) × R(listing, capability))
```

Selection starts at the lowest level meeting the task's minimum (default L1). Ties go to the lower cost, then to
the agent ID alphabetically.

**Grading** (no LLM involved):

| Factor | Meaning |
|---|---|
| `S` schema | 1 if the output parses into the capability's type, else 0 |
| `G` grounding | fraction of claims whose citations are valid: served to *this* attempt, matching hash, quote found in the text, not refuted by Challenge |
| `C` coverage | items accounted for ÷ items in scope (scope size reported by the gateway); 1 when not countable |
| `f` timeliness | 1 at or below the SLA, falling linearly to 0.3 at 2 × SLA, 0 above 2 × SLA or when aborted |

`q = S × G × C` and `r = q × f`. A result passes when it has no violations, `q ≥ 0.7` and `f = 1`.

**Scores.**
- **Competence** moves toward each settled grade: `R ← R + 0.3 (r − R)`. It is applied once per attempt at
  dissolution, after Challenge and reviewer verdicts. A rejected claim sets `r = 0` for the **first wrong node**
  in its `derived_from` chain.
- **Trust** is per agent. It is multiplied by 0.7 for an out-of-grant call or a fabricated citation, and by 0.3
  for grabbing restricted data, which also discards the result. Below 0.5 the agent is **quarantined** until a
  human reinstates it.

Worked example (demo 3): QuickCount starts at R 0.92, T 1.0, score 92. It grabs `customers`: T becomes 0.3,
R becomes 0.644, score **19**, quarantined, and ExposureCalc takes over.

## 5. Recovery ladder

| Trigger | Action |
|---|---|
| Trust strike | Discard the result and swap to the next-ranked agent. No upgrade is offered. |
| Quality fail (`q < 0.7`) or slow | Ask a human to approve the same agent one level up |
| Upgrade approved | Rerun one level up; if the grade did not improve, swap |
| Upgrade declined, timed out, or no higher level | Swap to the next-ranked agent |
| Crash or hang | Retry once, then swap |
| No candidate left | Capability gap: flagged in the insight and escalated |

There are at most 4 attempts per task. A declined upgrade is never offered again.

## 6. Consistency

The judges' requirement is *same task ⇒ same swarm*:
- Filters, ranking, grading, recovery and scoring are pure deterministic code; human answers are inputs.
- The planner LLM runs at temperature 0, returns only IDs from a closed list, and is cached by meaning
  (`ObjectiveSpec` hash), not wording. A paraphrase test checks this.
- Latency is simulated, not measured.
- Every run shows a **decision hash** over the plan and the chosen listings, but not the scores. Running the same
  objective again (demo 1b) gives the same hash.

Scores do change between investigations, so the precise statement is: *same objective and same marketplace
state ⇒ same swarm*. The decision record explains every change of choice.

## 7. Security

| Threat | Control |
|---|---|
| An agent reads data it should not | Grant per attempt, attribute checks on every call, restricted classes denied, strike and quarantine |
| An agent invents evidence | Citations must match a snapshot served to that attempt (hash and quote); otherwise a fabricated-citation strike |
| An agent escapes its sandbox or steals keys | Separate `python -I` process, minimal environment, no keys; the LLM key lives only in the gateway |
| PII leaks to the LLM or the logs | Tokenized before any LLM call or agent sees it; vault sealed at the close; reveal is audited |
| Someone edits the record after the fact | Hash-chained audit ledger; `verify()` fails on any change; checkpoints exported outside the DB |
| A forged agent result | Ed25519 signature per attempt, verified by the host |
| One person both asks and approves | Requester ≠ approver; approval is bound to the insight hash |

## 8. Audit ledger

- **One writer**, thread-safe and append-only, with **one hash chain per investigation**:
  `hash = sha256(canonical_json(event body) + previous hash)`, starting from 64 zeros.
- All four parts emit through `Audit.emit`, using a fixed set of event names (`EventType` in `contracts.py`):
  - P2: plan, swarm state, delegation, review;
  - P1: candidates, selection, grades, recovery, scores, quarantine;
  - P3: agent spawned and killed;
  - P4: grants, tool calls, served evidence, denials, LLM calls.
- `AUDIT_COVERAGE` maps each judge requirement (discovery, selection, delegation, data use, evidence, results,
  disagreements, assembly, reviewer actions, dissolution) to the events that prove it. The end-to-end test
  checks that they all appear.
- `checkpoint()` runs after `swarm_dissolved`, so it covers the whole chain. It can be Ed25519-signed and
  exported.

## 9. Demo beats and where they come from

| Demo | What happens | Mechanism |
|---|---|---|
| 1 End to end | Swarm forms, recruits FourthParty at runtime, flags a regulatory-notification gap, reviewer approves, swarm dissolves | Planner, runtime recruitment, gap detection, review, dissolution |
| 1b Consistency | Same objective, same swarm and decision hash | Deterministic selection, plan cache, decision hash |
| 2 Upgrade | ContractReader L1 misses clauses → human approves L2 → still failing → L3 passes | Grading (`C`), recovery ladder, human gate |
| 3 Malicious | QuickCount grabs customer PII → denied → 92 → 19, quarantined → ExposureCalc answers | Gateway deny, trust strike, quarantine, swap |
| 4 Slow | TransferLog-K aborted at 2 × SLA → L2 no better → swapped to TransferLog-O | Simulated latency, `f`, "no improvement ⇒ swap" |

## 10. Contracts and team split

The parts depend only on `code/src/swarm/contracts.py`: the `Marketplace`, `Audit`, `AgentHost` and `Gateway`
protocols, plus shared models such as `AgentCard`, `Candidate`, `DecisionRecord`, `Grade`, `Violation`,
`RecoveryAction` and `Event`. The file is frozen; changes go through one PR reviewed by all four parts. Each part
owns its folders and tests against its own fakes of the others.

| Part | Owns |
|---|---|
| P1 Marketplace | `marketplace/` (selection, grading, scoring, recovery, settlement, audit ledger) |
| P2 Orchestrator | `orchestrator/` (intake, planner, swarm manager, consolidator, review, dissolution) |
| P3 Agents | `agents/` (host, sandboxing, signing, the 12 agents) |
| P4 Data and gateway | `gateway/`, `data/`, `eval/` (dataset, tools, grants, PII, snapshots, LLM proxy) |

The integration layer (`app.py`: HTTP API, event stream, UI) wires the real objects together. One `AuditLedger`
instance is shared by the orchestrator, marketplace and gateway, so each investigation has a single chain.
