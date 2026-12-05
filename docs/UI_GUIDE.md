# UI guide

How the UI talks to the swarm. The API is `code/src/swarm/app.py` (PLAN §11.3). Every example below is a
real response from it, shortened where marked `…`.

Run the API locally (reads `.env`, serves on port 8080):

```bash
PYTHONPATH=code/src python -m swarm.app
```

Or in Docker: `docker build -t swarm . && docker run --rm -p 8080:8080 --env-file .env swarm`.

## 1. Ground rules

- **The UI only talks to this API.** No API keys and no LLM calls in the browser: the model lives on the
  server, behind the gateway.
- **Ship static files** (HTML/JS/CSS, or a React/Vite build output). They will be served by the same container
  at `/`, because judges build and run one Dockerfile.
- **Bundle every asset.** Judges may run without internet: no CDN fonts, scripts or icon libraries.
- **Make the API address configurable.** During development the UI runs on its own port; the API allows that
  through `CORS_ORIGINS` in `.env` (default `*`).
- **Don't use `/` or `/health` for UI routes.** `/` will serve the UI; Docker's health check uses `/health`.

## 2. Endpoints

| Call | Use in the UI |
|---|---|
| `GET /api/info` | Domain, demo users, the 4 example prompts |
| `POST /api/investigations` | The prompt box. `{"objective": str, "requester"?: str, "consistency_check"?: bool}` → `201 {"investigation_id"}` |
| `GET /api/investigations/{id}` | Everything about one investigation (section 3). Re-fetch it whenever an event arrives |
| `GET /api/investigations/{id}/events` | Live timeline, as Server-Sent Events (section 4) |
| `POST /api/requests/{request_id}` | Approve/deny buttons. `{"decision": "approve"\|"deny", "by": str}` |
| `POST /api/investigations/{id}/review` | Final review. `{"decision": "approve"\|"reject"\|"further", "by": str, "note"?: str, "rejected_claims"?: [claim_id], "insight_hash": str}` → `{"child_id"}` (set for `further`: a new linked investigation) |
| `GET /api/agents` | Marketplace scoreboard |
| `GET /api/investigations` | Every investigation so far (id, state, objective, hashes, verdict): survives a page reload |
| `GET /api/investigations/{id}/audit` | The whole hash chain as JSON, `verified`, and the signed checkpoint(s) with `valid`: a "Verify audit trail" button and download |
| `GET /api/catalog?q=` | Searchable registry: every agent card (levels, cost, SLA, tools, permissions, domains, limitations, health) and capability matching the words in `q` |
| `GET /api/capabilities/{id}/candidates` | Who the marketplace would pick for a capability now, and why not each of the others |
| `POST /api/agents/{agent_id}/reinstate` | Lift a quarantine. `{"by": str, "note"?: str}`; approvers only |
| `POST /api/reset` | Rehearsal reset: scores, trust and quarantine back to their seeds; audit and past investigations kept. `{"by": str}`; approvers only; 409 while a swarm is running |
| `GET /health` | `{"status": "ok", "llm_configured": bool, "llm_available": bool}`; show a small "LLM on/off" badge (`llm_available` is also true when recorded answers can be replayed) |

Status codes to handle:

| Code | Meaning | Show |
|---|---|---|
| `201`/`200` | done | |
| `404` | unknown investigation or request (or the request was already answered) | refresh |
| `403` | not an approver (reinstate, reset) | the `detail` text |
| `409` | refused by a rule | the `detail` text, e.g. `"the requester cannot approve this request (maker-checker)"` or `"someone.else is not an approver"` |
| `422` | bad input (empty prompt, unknown decision), or a question that isn't about vendor risk | the `detail` text (for an off-topic question it says what the marketplace answers) |

`GET /api/info`:

```json
{
  "service": "agent-swarm-marketplace",
  "domain": "third_party_risk",
  "as_of": "2026-02-12",
  "demo_users": {"requester": "analyst.ana", "reviewer": "reviewer.raj"},
  "example_objectives": {
    "S1": "Cobalt Data Services reported a security incident on 3 Feb. What is our exposure, …",
    "S1B": "… (the same objective: the consistency rerun)",
    "S2": "Can PrintNest subcontract, and how fast must it notify us of a breach?",
    "S3": "How many of our customers' records does Cobalt hold, by data type?",
    "S4": "Has any other vendor received customer date-of-birth data in the last 12 months?"
  }
}
```

## 3. One investigation: `GET /api/investigations/{id}`

Top-level fields: `investigation_id`, `state`, `requester`, `parent_id`, `children`, `objective`, `spec`,
`plan`, `nodes`, `open_requests`, `insight`, `insight_markdown`, `insight_hash`, `decision_hash`, `verdict`,
`error`, `scope_entities`, `audit_verified`, `sealed`, `consistency_check`.

**`state`**: `FORMING → ACTIVE ⇄ AWAITING_HUMAN → CONSOLIDATING → IN_REVIEW → DISSOLVED`, or `HALTED`
(stopped safely; `error` says why).

**`nodes`**: one per capability in the swarm.

```json
{"capability": "exposure.count", "state": "DONE", "origin": "required",
 "chain": [["quickcount", "L1"], ["exposure-calc", "L1"]],
 "final": ["exposure-calc", "L1"], "reason": ""}
```

- `state`: `PENDING`, `RUNNING`, `WAITING_HUMAN`, `DONE`, `GAP` (no agent can do it), `FAILED`.
- `origin`: `required`, `prerequisite`, `runtime` (recruited mid-run: highlight it), `post_stage`.
- `chain`: every (agent, level) tried, in order. Above: QuickCount was tried first, then swapped for
  ExposureCalc. That one line is demo 3.
- `final`: who delivered the result. `reason`: why it ended as a gap.

**`open_requests`**: what needs a human now. Each has `request_id`, `kind`, `payload`, `default` (always
`"deny"`).

`upgrade_approval` (demos 2 and 4):

```json
{
  "request_id": "INV-97540a652064:HR1",
  "kind": "upgrade_approval",
  "payload": {
    "task_id": "INV-97540a652064:evidence.contract.review",
    "capability": "evidence.contract.review",
    "from": ["contract-reader", "L1"],
    "to": ["contract-reader", "L2"],
    "failed_checks": ["Found 1 of 4 required items (missing: incident_notification, subcontracting, audit_rights)."],
    "grade": {"S": 1.0, "G": 1.0, "C": 0.25, "f": 1.0, "q": 0.25, "r": 0.25, "reasons": ["…"], "violations": []},
    "extra_cost": 1
  },
  "default": "deny"
}
```

- Show `failed_checks` as written, `from → to`, and `extra_cost`.
- An upgrade to L3 adds `"note": "sends tokenized text to the external LLM"`: show it as a warning.

`access_escalation`: an agent asks for restricted data. Payload: `agent_id`, `resource`, `data_class`,
`reason`, `approver_role`, `max_minutes`, `still_tokenized`.

`final_review`: appears in `IN_REVIEW`. Answer it **only** with the review endpoint, not `/api/requests`.

```json
{"request_id": "INV-97540a652064:HR2", "kind": "final_review",
 "payload": {"insight_hash": "59ae961b…", "decision_hash": "96fe6391…"}, "default": "deny"}
```

**`insight`**: the report, once the state is `IN_REVIEW`. Fields: `swarm`, `findings`, `hypotheses`,
`contradictions`, `unsupported`, `gaps`, `open_questions`, `confidence`, `confidence_formula`,
`decision_hash`, `narrative`, `narrative_label`. A finding:

```json
{
  "claim_id": "exposure-calc:2f006a0180be",
  "agent_id": "exposure-calc",
  "capability": "exposure.count",
  "subject": "V-07",
  "predicate": "customers_exposed",
  "polarity": "supports",
  "value": "48210",
  "statement": "V-07 holds name for 48,210 customers via FD-3.",
  "verdict": "unchallenged",
  "citations": [{"evidence_id": "DS-V-07-name",
                 "quote": "V-07 (Cobalt Data Services) holds name for 48,210 customers, via FD-3."}]
}
```

- Show every finding with its citations: the evidence ID and the exact quote.
- `narrative` is an LLM summary: **always show `narrative_label` ("unvalidated") next to it.**
- `insight_markdown` is the whole report pre-rendered, if a quick view is enough.

## 4. Live timeline: `GET /api/investigations/{id}/events`

Server-Sent Events, numbered from 0, hash-chained, each with a UTC timestamp `ts` (also hashed). Runs finish in
about a second, so replay the timeline at a readable pace rather than as it arrives. Each message:

```
id: 17
event: human_request_opened
data: {"seq":17,"investigation_id":"INV-97540a652064","type":"human_request_opened","actor":"orchestrator",
       "payload":{"kind":"upgrade_approval","request_id":"INV-97540a652064:HR1","timeout_s":120.0,"payload":{…}},
       "prev_hash":"6feb9ebc…","hash":"…"}
```

```js
const TYPES = ["investigation_created", "plan_validated", /* … every type in the table below */ "audit_checkpoint"];
const es = new EventSource(`${API}/api/investigations/${id}/events`);
for (const t of TYPES) es.addEventListener(t, e => {   // events are named, so onmessage never fires
  const ev = JSON.parse(e.data);
  addToTimeline(ev);
  refetchInvestigation(id);           // nodes, requests and insight come from GET
  if (t === "audit_checkpoint") es.close();
});
```

- **Close the stream yourself.** The server ends it after the swarm closes (`audit_checkpoint` is last), but
  `EventSource` reconnects on its own.
- **Reconnects are free.** The browser sends `Last-Event-ID` and the server resumes after it.

Group the timeline by phase:

| Phase | Event types |
|---|---|
| Understanding | `investigation_created`, `objective_parsed`, `plan_proposed`, `plan_validated`, `capability_gap` |
| Marketplace | `candidates_considered`, `candidate_rejected` (the "why not X" reason), `agent_selected` (with score) |
| Work | `task_delegated`, `agent_spawned`, `grant_opened`, `tool_call`, `evidence_served`, `result_received`, `result_graded` |
| Trouble | `access_denied`, `budget_aborted`, `agent_killed`, `recovery_decided`, `score_changed`, `agent_quarantined` |
| Humans | `human_request_opened`, `human_request_answered` |
| Changing need | `artifact_posted`, `need_detected` (then a node with origin `runtime`) |
| Close | `claim_challenged`, `contradiction_found`, `insight_assembled`, `review_decision`, `grants_revoked`, `swarm_dissolved`, `audit_checkpoint` |

The full list is `EventType` in `code/src/swarm/contracts.py`.

## 5. Marketplace: `GET /api/agents`

One row per (capability, agent, level):

```json
{"capability": "evidence.assessment.read", "agent_id": "assessment-reader", "level": "L1",
 "trust": 1.0, "competence": 0.83, "competence_label": "qualification seed",
 "score": 83, "cost": 1, "health": "up", "quarantined": false}
```

- `score = round(100 × trust × competence)`. Trust is per agent; competence per agent, level and capability.
- Show the `competence_label` ("qualification seed") until the agent has real results.
- Show quarantined agents with a badge; they are never selected until a human reinstates them.
- Re-fetch after each investigation to animate score changes.

## 6. The human side

- **A "who am I" switch.** The analyst (`requester`) starts investigations; the reviewer approves and
  reviews. The same person can't do both: the server answers `409` (maker-checker). Use the names from
  `/api/info`.
- **Only approvers approve.** The demo reviewer (`APPROVERS` in `.env`, default `reviewer.raj`) is the only
  name allowed to approve requests, review, reinstate or reset; anyone else gets `409`/`403`.
- **Approvals time out.** `timeout_s` (600 s by default, `APPROVAL_TIMEOUT_S`) is in the `human_request_opened`
  event; no answer means deny. Show a countdown.
  Show a countdown.
- **Bind the review.** Send the `insight_hash` the reviewer was looking at; a changed report is refused.
- **Redacted data.** Text like `<NAME_ab12cd34>` stands for customer data. Show it as a redacted chip;
  there is no endpoint to reveal it.

## 7. Screens for the four demo beats

1. **Investigate:** a prompt box, plus one button per example prompt from `/api/info`.
2. **Swarm view (the centre of the demo):** nodes with their `chain`, live from the event stream.
   - **Demo 1:** the swarm forming, FourthParty appearing mid-run (`origin: "runtime"`), the regulatory
     notification gap.
   - **Demo 1b:** the same prompt sent with `"consistency_check": true`: same swarm, same decision hash,
     no score changes.
   - **Demo 2:** the upgrade card, L1 → L2 → L3, scores moving.
   - **Demo 3:** `access_denied` on QuickCount, its score dropping 92 → 19, the quarantine badge, the swap to
     ExposureCalc.
   - **Demo 4:** `budget_aborted` (over 2× SLA), upgrade, still slow, swap to TransferLog-O.
3. **Report:** findings with citations, hypotheses, contradictions, gaps, open questions, the confidence
   formula, and approve / reject / ask-for-more buttons.
4. **Marketplace:** the scoreboard, with the "why not" reasons from `candidate_rejected` (e.g. PolicyWatch:
   health down; Legal Counsel: needs privileged data).
5. **Consistency and audit:** the `decision_hash` on every run, `audit_verified`, `sealed`, and the grants
   revoked at dissolution.

## 8. Known limits

- **The marketplace learns, so each demo shows its beat once per reset.** After demo 3 QuickCount is
  quarantined, after demo 4 TransferLog-O is preferred, so a second run picks the better agent straight
  away (worth showing as learning). Before a rehearsal or a repeat, call `POST /api/reset`.
- **Without an LLM, L3 is never offered** (no key and no recorded answers): demo 2 then stops at L2 and its
  2 clauses are kept as a partial answer.
- **Scores change at dissolution** (after the final review), except trust strikes, which are immediate.
  So the UI must send the final review, or the score changes of demos 2 and 4 never appear.
- A server restart loses all investigations: the audit ledger is in memory.
- There is no login: `requester` and `by` are names the caller states.
