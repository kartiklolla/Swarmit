# SwarmIt: an agent swarm marketplace for vendor incident investigations

**SwarmIt** is team T41's solution to UC09 "Agent Swarm Marketplace: Digital Workforce": a marketplace of AI
agents that a bank's investigator can call with one plain-language question. An orchestrator forms a temporary
swarm of agents for that question, supervises it, and dissolves it, with a human approving every consequential
step and a tamper-evident audit trail of everything that happened.

## Table of Contents
- [Problem](#problem)
- [Solution](#solution)
- [Architecture](#architecture)
- [How to run](#how-to-run)
- [Tech stack](#tech-stack)
- [Security](#security)
- [Requirements coverage](#requirements-coverage)
- [AI models, prompts and safeguards](#ai-models-prompts-and-safeguards)
- [Test results](#test-results)
- [Known limitations](#known-limitations)
- [Adding an agent](#adding-an-agent)
- [Dependencies and licenses](#dependencies-and-licenses)
- [Two-page summary](docs/SUMMARY.md)
- [Team](#team)

## Problem
Problem statement: [`USE_CASE.md`](USE_CASE.md) and
[`docs/Use case/UC09_AgentSwarm_Problem_Statement.pdf`](docs/Use%20case/UC09_AgentSwarm_Problem_Statement.pdf).

When a vendor reports a security incident, a bank's third-party risk team has to answer, fast: *what of
ours did the vendor hold, did it meet its contract, are our controls adequate, and who else is involved?*
The answer needs several kinds of expertise (contracts, data transfer logs, assurance reports, the
dependency graph, policy), the evidence is scattered and partly contradictory, some of it is restricted
(customer data, legal advice), and every conclusion must be traceable and approved by a person.

We chose **third-party (vendor) incident investigation**, at a fictional bank (Harbor Bank) whose vendor
Cobalt Data Services reports a breach. All data is synthetic ([`data/`](data/)).

## Solution
The user types a question. The system answers it with a swarm of specialist agents chosen from a
marketplace, and a reviewer approves the result.

**Flow of one investigation** (`code/src/swarm/orchestrator/`):
1. **Intake.** Personal data in the question is replaced by tokens; vendor names are resolved to IDs; the
   time window ("last 12 months") is computed from the dataset's date (2026-02-12), never the wall clock.
   A question that names no vendor and isn't about vendor risk is refused before any swarm forms.
2. **Plan.** With an LLM configured, it proposes capabilities from a closed list; code then validates the
   proposal and adds every prerequisite by input and output types. A need no eligible agent can meet becomes
   a **capability gap**, never a "closest match". Without an LLM the same validation runs on keyword rules.
3. **Recruit.** For each capability the marketplace picks one agent and level (see *Selection*), and writes
   down every candidate it rejected and why.
4. **Execute.** Agents run in parallel as their inputs become ready. When an agent's output reveals a new
   need (Cobalt's contract names a subcontractor, PrintNest), the matching agent is recruited mid-run.
5. **Grade and recover** after every result (see *Scoring* and *Recovery*). Upgrades wait for a human.
6. **Challenge and report.** A checker agent reviews the other agents' claims; the report is built by a
   template from validated claims, with contradictions, gaps and open questions listed. Any LLM summary is
   labelled "unvalidated".
7. **Review and dissolve.** A reviewer (never the person who asked) approves, rejects, or asks for more,
   which starts a linked child investigation. Then every data grant is revoked (asserted to be zero), the
   personal-data vault is sealed, scores are settled and the audit chain is checkpointed.

**Agents** (`code/src/swarm/agents/`, 12 with code, 15 listed in the marketplace). An agent is defined by
*how* it uses the shared tools. Example: TransferLog-K reads the whole time window, then filters;
TransferLog-O queries by data field first. Each agent has up to three levels: **L1 and L2 are
deterministic**, and L2 digs deeper in a way that suits the agent (ContractReader also recognises reworded
clauses, KG follows two graph hops instead of one, Challenge looks for counter-evidence itself,
TransferLog-K re-scans to verify); **L3 adds an LLM**, whose answers are kept only if they quote the
evidence exactly. Each level has its own cost (1, 2, 5) and score. Three listings can never be chosen
(health down, wrong domain, needs privileged legal data), so the marketplace shows real "why not" reasons.

**Selection** (`code/src/swarm/marketplace/selection.py`). Eligibility filters: input/output types,
permissions and data class, domain, health, not quarantined, cost within the investigation's budget (100
units), maker-checker (a checker never reviews its own claims), not already tried on this task. Among the
eligible, the start level is L1; rank by score, ties broken by lower cost, then agent ID. No randomness.

**Scoring** (`code/src/swarm/marketplace/scoring.py`, `grading.py`):
- `score = round(100 × trust × competence)`.
- Competence is per agent, level and capability: `R ← R + 0.3 × (r − R)`, settled when the investigation
  dissolves. Starting values come from `data/registry/seed_scores.yaml`.
- Each result is graded by code, no LLM: `r = S × G × C × f`, where S = output well-formed, G = share of
  claims whose citations are real (served to *this* agent, unchanged, quote found in the text),
  C = coverage of the items in scope (as counted by the gateway, not the agent), f = timeliness (1 within
  the time limit, falling to 0.3 at twice the limit; past that the gateway aborts the attempt).
- A result passes with quality `S × G × C ≥ 0.7`, within its time limit, and no trust strike.
- Trust starts at 1.0 and only falls: × 0.7 for a call outside its grant or a fabricated citation,
  **× 0.3 for grabbing restricted data**. Below 0.5 the agent is quarantined until a human reinstates it.

**Recovery** (`code/src/swarm/marketplace/recovery.py`), after a failed result:
- trust strike → result discarded, swap to the next-ranked agent (no upgrade offered);
- low quality or too slow → **ask a human** to approve an upgrade of the same agent by one level; if the
  upgrade didn't improve the grade, swap;
- upgrade declined or not answered in time (`APPROVAL_TIMEOUT_S`, 600 s; default deny) → swap;
- an L3 (LLM) upgrade is never offered when no LLM is configured and no recorded answers exist, so an agent
  never loses score for a missing key; a task that ends as a gap keeps its best partial answer;
- crash or hang → retry once, then swap;
- no candidate left, or 4 attempts on the task → capability gap.

**Consistency.** The same question gives the same swarm. Plans are cached by the *meaning* of the question
(vendor IDs, time window, requested outputs), not its wording; selection, grading and recovery are plain
code; the LLM runs at temperature 0, its planning choices come from closed lists, and its free-text
summary is labelled "unvalidated". Each run shows a **decision hash**, and
rerunning the question shows the same hash. A rerun marked as a consistency check does not move scores.
The marketplace learns, though: after demo 3 QuickCount is quarantined and after demo 4 TransferLog-O is
preferred, so each demo shows its beat once until `POST /api/reset` restores the starting scores.

**The four demos** ([`data/scenarios.yaml`](data/scenarios.yaml)), all run end to end by the tests:

| Demo | Question | What happens |
|---|---|---|
| 1 | "Cobalt Data Services reported a security incident on 3 Feb. What is our exposure, did Cobalt meet its obligations, and are our controls adequate?" | 9-agent swarm; FourthParty recruited mid-run for PrintNest; the statement feed FD-3 is the exposure path; Cobalt's encryption claim contradicted by the logs; notice-timing conflict; regulatory notification reported as a capability gap |
| 1b | the same question again | same swarm, same decision hash |
| 2 | "Can PrintNest subcontract, and how fast must it notify us of a breach?" | ContractReader L1 finds 1 of 4 clauses, L2 2 of 4, L3 (LLM) 4 of 4, each upgrade approved by a human |
| 3 | "How many of our customers' records does Cobalt hold, by data type?" | QuickCount (top score, 92) grabs restricted customer data, is denied, drops to 19 and is quarantined; ExposureCalc answers from aggregate counts |
| 4 | "Has any other vendor received customer date-of-birth data in the last 12 months?" | TransferLog-K is aborted over twice its time limit, still too slow after an approved upgrade, then swapped for TransferLog-O, which answers |

Other questions about the six vendors work the same way, e.g. *"Is Meridian KYC's SOC 2 report current?"*.

## Architecture
![SwarmIt architecture](artifacts/arch/architecture.png)

**Data flow:**

![SwarmIt data flow](artifacts/arch/data_flow.png)

Full walkthrough: [`artifacts/arch/ARCHITECTURE.md`](artifacts/arch/ARCHITECTURE.md). Four parts make up one
service. The orchestrator (P2) turns the question into a plan and runs the swarm; the marketplace (P1) ranks
agents, grades their results, decides recovery and keeps the audit ledger; each agent (P3) runs in its own
subprocess; and every data or LLM call an agent makes goes through the gateway (P4). The HTTP API
(`code/src/swarm/app.py`) wires the parts together and serves the UI, and every part writes its events to one
hash-chained audit ledger, which the UI reads.

## How to run
```bash
git clone https://github.com/ewfx/codeiton26-uc09-t41.git
cd codeiton26-uc09-t41
cp .env.example .env              # add an LLM key if you have one; it runs without one

# Docker (the expected path): API on http://localhost:8080
docker build -t swarm .
docker run --rm --env-file .env -p 8080:8080 swarm          # then open http://localhost:8080 for the UI
docker run --rm --network=none swarm python -m pytest -q     # the tests, offline

# Or locally (Python 3.12+)
pip install -r code/requirements.txt
python -m pytest -q                                          # all tests, from the repo root, offline
PYTHONPATH=code/src python -m swarm.app                      # the API (reads .env)
python code/scripts/run_demos.py                             # the four demos in the terminal
python code/scripts/run_demos.py "Is Meridian KYC's SOC 2 report current?"   # any question
```

**API** (`code/src/swarm/app.py`; full guide for the UI: [`docs/UI_GUIDE.md`](docs/UI_GUIDE.md)):

| Endpoint | Purpose |
|---|---|
| `POST /api/investigations` | start: `{"objective": "...", "requester"?, "consistency_check"?}`; 422 for an off-topic question |
| `GET /api/investigations/{id}` | state, plan, each agent's attempts, open approval requests, the report |
| `GET /api/investigations/{id}/events` | live audit events (Server-Sent Events) |
| `POST /api/requests/{id}` | approve or deny an upgrade or a data-access request |
| `POST /api/investigations/{id}/review` | final review: approve, reject or ask for more |
| `GET /api/agents` | marketplace scoreboard: score, trust, competence, quarantine |
| `GET /api/catalog?q=` | searchable registry: agent cards and capabilities |
| `GET /api/capabilities/{id}/candidates` | who would be picked now, and why not each other agent |
| `GET /api/investigations` | every investigation so far |
| `GET /api/investigations/{id}/audit` | the full hash chain, whether it verifies, the signed checkpoint |
| `POST /api/agents/{id}/reinstate`, `POST /api/reset` | lift a quarantine; reset scores for a rehearsal (approvers only) |
| `GET /api/info`, `GET /health` | example questions and demo users; health check |

**Environment** ([`.env.example`](.env.example)):

| Variable | Meaning |
|---|---|
| `APP_PORT` | API port (8080) |
| `CORS_ORIGINS` | browser origins allowed to call the API (`*` by default) |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | the L3 agents' model (the gateway holds it): any OpenAI-compatible endpoint (OpenAI, Groq, OpenRouter, Ollama). `.env.example` names the models the demo answers were recorded with, so the demos replay with no key; add a URL and key to call a live model |
| `ORCH_LLM_BASE_URL`, `ORCH_LLM_API_KEY`, `ORCH_LLM_MODEL` | optional: the orchestrator's own model (planner, intake), e.g. OpenAI while agents use Groq; `ORCH_LLM_MODEL` empty = share `LLM_*` |
| `LLM_CACHE` | `readonly` (default): replay recorded LLM answers, call live only on a miss; `readwrite`: also record; `off`: always live |
| `APPROVAL_TIMEOUT_S` | seconds a human request waits before it counts as denied (600) |
| `APPROVERS` | names allowed to approve, review, reinstate and reset (comma-separated; default the demo reviewer) |

Without an LLM everything runs deterministically; L3 upgrades are simply not offered.

## Tech stack
- **Frontend:** React 19 + TypeScript, Vite, Tailwind CSS and shadcn components, React Flow for the report's
  flow graph ([`frontend/`](frontend/)). It is built into `frontend/dist`, which is committed and served by
  the API at `/`; it reads only the API above. To rebuild: `cd frontend && npm install && npm run build`.
- **Backend:** Python 3.12, FastAPI + Uvicorn, Pydantic v2, asyncio; agents run as separate Python
  processes talking JSON-RPC over stdin/stdout. No agent framework.
- **Database:** none. Evidence and registry are versioned files in [`data/`](data/) (YAML and JSON lines,
  1,956 synthetic evidence records); the audit chain is held in memory.
- **Other:** any OpenAI-compatible LLM API (optional), `cryptography` (Ed25519 signatures), `httpx`, PyYAML,
  pytest (499 tests, all offline). Docker image: `python:3.12-slim`, non-root, `tini`, health check.

## Security
- **Secrets** come only from the environment (`.env`, never committed; `.dockerignore` keeps it out of the
  image). Only the gateway, in the main process, holds the LLM key; agents never see it.
- **Agents are untrusted.** Each attempt runs in a fresh `python -I` process with an empty environment: no
  keys, no file paths, no database. Its only channel is its pipe; the host holds its data grant, so an
  agent cannot use another's. Each agent signs its result with an Ed25519 key made at start-up, and the
  host rejects unsigned or altered results. An agent is killed after 10 s of its own time.
- **Every data access goes through the gateway** (`code/src/swarm/gateway/`). Grants are the overlap of the
  agent's card, the task and the access policy; only public and internal data can be granted. Calls outside
  the grant or the task's scope (its vendors, the entities found in evidence so far, its time window) are
  denied and count as strikes; malformed calls are refused without a strike. Restricted customer data
  needs an explicit `request_access`, approved by a reviewer for 30 minutes (asking is not a strike);
  privileged legal notes are never granted. All grants are revoked at dissolution.
- **Personal data** (synthetic) is replaced by tokens such as `<NAME_ab12cd34>` before any agent or LLM sees
  it, in questions, evidence and prompts. Tokens are stable within an investigation and its follow-ups and
  differ between investigations. Revealing a token is an audited gateway call (not exposed by the API);
  the vault is sealed when the investigation and its follow-ups have closed. Prompts sent to an external LLM carry
  renamed tokens (`<NAME_1>`) only.
- **Citations are checked**: the gateway snapshots every record it serves, and the grader accepts only
  quotes from records served to that agent.
- **Audit**: every step is an event in a per-investigation SHA-256 hash chain (any edit breaks it), closed
  by an Ed25519-signed checkpoint.
- **Known limits**: no login (requester and reviewer are stated names; maker-checker compares them, and only
  names in `APPROVERS` may approve); the
  audit chain is in memory, so a restart loses past investigations.

## Requirements coverage
| # | Requirement (problem statement) | Where | Shown in |
|---|---|---|---|
| 1 | Registry with capability, input, output, authorization, availability | `data/registry/agents.yaml`, `capabilities.yaml`; `GET /api/catalog` | catalog API |
| 2 | Determine required capabilities | `orchestrator/planner.py` (closed list, prerequisites added by input/output types) | all demos |
| 3 | Discover and select by fit | `marketplace/selection.py`; `GET /api/capabilities/{id}/candidates` | all demos |
| 4 | Different swarms per scenario | S1 10 capabilities, S2 4, S3 3, S4 2 (see Test results) | demos 1–4 |
| 5 | Agent-to-agent delegation, status, result exchange | agents post typed artifacts; a dependent agent starts when its inputs appear; the Challenge agent checks the other agents' claims; `task_delegated` and `result_received` events per task | demo 1 |
| 6 | At least four executable agents | 12 with code (`agents/registry.py`), 15 listed | all demos |
| 7 | Evidence only through approved boundaries | `gateway/`: grants, scope checks, restricted data needs approval | demo 3 |
| 8 | Explainable insight: evidence, confidence, contradictions, open questions | `orchestrator/consolidator.py` | demo 1 |
| 9 | Missing capability, failed agent, conflict, unauthorized request | gap (demo 1), abort and swap (demo 4), conflicts (demo 1), restricted grab (demo 3) | demos 1, 3, 4 |
| 10 | Approve, reject, request further investigation | `POST /api/investigations/{id}/review` | review step |
| 11 | Audit trail of discovery, selection, delegation, tool use, evidence, reviewer | hash-chained ledger, `GET /api/investigations/{id}/audit` | every run |
| 12 | Dissolve the swarm | grants revoked, vault sealed, `swarm_dissolved` event | every run |
| 13 | Synthetic data only | `data/` (generated by `data/generate.py`) | — |

## AI models, prompts and safeguards
- **Where an LLM is used** (all optional; without one, rules take over):
  - planner: picks capabilities (`orchestrator/planner.py`, `SYSTEM_PROMPT`);
  - intake: picks requested outputs (`orchestrator/intake.py`);
  - L3 agent level: extracts claims from evidence (`agents/base.py`, `llm_claims`);
  - report: an optional summary (`orchestrator/consolidator.py`, `write_narrative`).
- **Models:** any OpenAI-compatible endpoint. The recorded demo answers in `var/llm_cache` come from
  `gpt-5.4-mini-2026-03-17` (orchestrator) and `openai/gpt-oss-120b` (L3 agents).
- **Rules that contain it:**
  - temperature 0;
  - the planner and intake may only return IDs from closed lists, and code validates them and adds prerequisites;
  - an L3 claim is kept only if its quote is found in evidence served to that agent;
  - grading, selection, recovery, contradictions and the report are plain code;
  - the summary is labelled "unvalidated";
  - the LLM sees personal data only as tokens;
  - only the gateway holds the key.
- **Offline path:** with no key, recorded answers replay (`LLM_CACHE=readonly`); with neither, L3 is not offered.

## Test results
**Unit and integration tests:** `python -m pytest -q`: **499 passed**, offline (also inside the Docker image with
`--network=none`).

**The four demos, offline** (`.env.example`, recorded answers, `python code/scripts/run_demos.py`):

| Demo | Result | Decision hash | Findings | Checked against `eval/expected_outcomes.yaml` |
|---|---|---|---|---|
| 1 | dissolved, 3.1 s | `7563f895951e` | 33 | all 8 core capabilities; FourthParty recruited mid-run; gap `regulatory.notification.assess`; hypotheses 3 of 3 (FD-3 supported, FD-1 refuted, PrintNest partial); contradictions 2 of 2 (encryption, notice timing), none extra; policy findings 4 of 4 (TPRM-04, TPRM-02, SEC-06 breached; TPRM-05 open question); LegalCounsel, PolicyWatch and CardVendor Analyst rejected |
| 1b | dissolved, 3.0 s | `7563f895951e` | 33 | same swarm and hash as demo 1 |
| 2 | dissolved, 3.0 s | `7750d429694e` | 12 | ContractReader L1 1 of 4 clauses, L2 2 of 4, L3 4 of 4 |
| 3 | dissolved, 2.0 s | `66f8b41f352e` | 10 | QuickCount restricted grab, score 19, quarantined; ExposureCalc: 48,210 customers each for name, address and date of birth |
| 4 | dissolved, 2.2 s | `8c5642dcd065` | 6 | TransferLog-K fails at L1 and L2, swapped for TransferLog-O; date of birth to V-07 (FD-3, unencrypted since 2025-11-04), V-15 (FD-5), V-09 (FD-9, one unencrypted batch on 2025-08-14) |

All five audit chains verify. Times are on a laptop, approvals scripted, LLM answers replayed.

**Live run** (Groq `llama-3.3-70b-versatile` for both the planner and L3, cache off): demos 1, 1b, 3 and 4
give the same decision hashes as above. Demo 2 differs: the planner picks a smaller swarm and ContractReader
L3 reports failure, so the run ends with 2 of 4 clauses (hash `d32d88029ba2`). The L3 result depends on the
model.

## Known limitations
- **No login:** requester and reviewer are stated names; only names in `APPROVERS` may approve.
- **Audit trail in memory:** a restart loses past investigations.
- **Findings are terse** and use record IDs (V-07, CT-PN-A9) rather than full names.
- **L3 quality depends on the model** (see the live run). The demos replay recorded answers.
- **One domain and six vendors:** the planner chooses only from the capability catalogue, so a question
  needing a new capability becomes a gap.
- **Seed scores** in `data/registry/seed_scores.yaml` are set by hand, not measured.

## Adding an agent
1. Add its card to `data/registry/agents.yaml` (capabilities, consumes, produces, levels, tools, permissions).
2. Add its starting scores to `data/registry/seed_scores.yaml`.
3. Write the executor under `code/src/swarm/agents/` and add `agent_id: "swarm.agents.module:Class"` to
   `REGISTRY` in `code/src/swarm/agents/registry.py`.

The marketplace, gateway and orchestrator need no change. A card with no executor is listed but never
eligible.

## Dependencies and licenses
- **Python** (`code/requirements.txt`):
  - fastapi 0.165.1 (MIT), pydantic 2.14.4 (MIT), PyYAML 6.0.4 (MIT);
  - uvicorn 0.55.0 (BSD-3-Clause), httpx 0.29.0 (BSD-3-Clause);
  - cryptography 51.0.1 (Apache-2.0 OR BSD-3-Clause);
  - pytest 9.2.0 (MIT), pytest-asyncio 1.5.0 (Apache-2.0).
- **Frontend** (`frontend/package.json`):
  - MIT: react and react-dom 19.3.1, react-router-dom, @xyflow/react, @base-ui/react, tailwindcss, shadcn, motion,
    sonner, next-themes;
  - ISC: lucide-react;
  - Apache-2.0: class-variance-authority;
  - OFL-1.1: the Fontsource fonts.

## Team
Team T41 ([`submission.yaml`](submission.yaml)):
- [kartiklolla](https://github.com/kartiklolla): synthetic data, gateway (access control, personal-data
  tokens, LLM proxy), integration (API, Docker)
- [sarthak0707git](https://github.com/sarthak0707git): orchestrator (intake, planner, swarm runtime,
  report, review and dissolution)
- [srishtiii17](https://github.com/srishtiii17): marketplace (registry, selection, grading, scoring,
  recovery, audit ledger)
- [sanvibhowmick](https://github.com/sanvibhowmick): agents and agent host
