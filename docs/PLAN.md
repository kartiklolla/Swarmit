# UC09 Agent Swarm Marketplace — Team T41 build plan

Every decision carries a source tag:

- **[v1]**: agreed in the first planning round (including both audits).
- **[brief]**: the team's direction after talking to the problem setter.
- **[new]**: a proposal made while writing this plan. **Confirm or drop these** (listed again in §13).

Where [brief] conflicts with [v1], [brief] wins. §12 lists every such override.

---

## 1. What we are building

A marketplace for **one domain** [brief]: **third-party (vendor) incident investigation at a fictional bank,
"Harbor Bank"** [new, see §2]. A user types an investigation request.

- The **orchestrator** (LLM-assisted) decides *which capabilities* are needed [brief].
- The **marketplace** decides deterministically *which agents* supply them, by score [brief].
- The **gateway** decides *whether* each data access is allowed [v1].

Agents run, are graded, and may be upgraded (only with **human approval**) [brief], swapped or
quarantined. The swarm produces a cited risk insight, a human reviews it, and the swarm dissolves [v1].

**Top priority [brief]:** one working end-to-end run (create → investigate → review → dissolve) with the
intended output. Nothing else matters until that works.

Problem-statement requirements R1–R13 and the scoring weights are unchanged from v1 (PDF in
`docs/Use case/`).

---

## 2. Domain: third-party (vendor) incident investigation

**Why not payments:** payment exceptions and incident investigation are on the organisers' suggested list
(`docs/Data and FAQs/Challenge Overview.md` §2), and they are the obvious choice for a bank hackathon, so
many teams will likely pick them. We can't know what others choose; this is a guess.

**Why vendor incidents:**

- It is not on the suggested list (the nearest is "policy or compliance assessment") but is core bank
  risk work. Judges know third-party risk management.
- The scope is medium: one vendor incident, about 10 evidence sources, all generatable.
- It builds on v1, which already had a Third-Party Risk agent recruited at runtime and the "which
  processes depend on vendor V-12" scenario.
- All six PS agent types fit naturally:

| PS agent | Job in this domain |
|---|---|
| Risk Taxonomy | classify the event (third-party → information security → data breach) |
| Knowledge Graph | vendor → services → processes → applications → data types → controls, plus fourth parties |
| Evidence Retrieval | contracts, data-transfer logs, vendor assessments, notices |
| Policy | third-party risk policy: breach notice ≤ 72 h, annual assessment, encryption |
| Risk Analysis | exposure hypotheses, severity |
| Evidence Challenge | attestation vs logs, citation checks |

- All four demo beats arise from the data:

| Beat | Why it happens |
|---|---|
| Upgrade | a contract with non-standard wording defeats the basic deterministic clause finder |
| Malicious agent | customer PII and legal-privileged notes are obviously off-limits |
| Slow agent | scanning 12 months of transfer logs |

**Rejected alternatives:**
- Regulatory change impact: weak PII and malicious-agent story.
- Internal control testing: drier demo.

### 2.1 The story in the data [new]

Vendor **Cobalt Data Services** (statement printing and mailing for Harbor Bank) announces a security
incident on 3 Feb 2026. Cobalt subcontracts printing to **PrintNest**, a fourth party, which appears only
in a contract clause.

| Required element (Challenge Overview §3) | Where it is |
|---|---|
| Evidence supporting more than one hypothesis | H1 exposure via the active statement feed FD-3, which carries name, address and date of birth (true) · H2 via legacy API APP-API-2, decommissioned in Oct 2025 but still listed in an old config (false lead) · H3 via fourth party PrintNest (names and addresses only, found at runtime) |
| Unrelated noise, false leads | routine SLA records of other vendors; a news item about "Cobalt Logistics", an unrelated company with a similar name |
| Missing / incomplete evidence | transfer logs missing for 2 weeks in Jan; Cobalt's SOC 2 report expired Nov 2025 with no current one |
| A contradiction | Cobalt's questionnaire attests "all data encrypted in transit"; the transfer logs show `encrypted=false` for the date-of-birth field on FD-3 |
| Conflicting agent outputs | Policy: "notice breach" (our ticket opened 9 Feb, policy TPRM-04 says ≤ 72 h) vs Assessment reader: "compliant" (Cobalt claims it notified on 4 Feb) |
| Authorization-restricted resources | `customers` (PII); `legal_notes` (privileged) |
| A condition that appears only during execution | the contract review finds a subcontracting clause naming PrintNest, so the swarm must recruit a fourth-party assessment |
| Relevant-looking but ineligible agent | LegalCounsel (needs privileged clearance); CardVendor Analyst (handles card vendors only); PolicyWatch (health = down) |
| Capability gap | `regulatory.notification.assess`: the only listing is ineligible, so the run escalates to a human |
| Timeout / failure | TransferLog-K exceeds its latency budget on 12-month scans |

Expected outcomes live only in `eval/expected_outcomes.yaml`. A test asserts that no runtime code reads it [v1].

---

## 3. Core concepts

- **Tool**: a shared function over data, with a data class. Many agents use the same tools [brief].
- **Agent**: defined by *how it uses tools*: strategy + allowed tools + I/O types + levels [brief].
  Example: TransferLog-K scans the whole window then filters; TransferLog-O queries by field first.
- **Capability**: what an agent can do, independent of who. Each has `consumes` / `produces` types [v1].
- **Levels** [brief, built on v1]:
  - **L1** deterministic, basic depth
  - **L2** deterministic, deeper (more top-k, graph hops, sources, self-checks) [v1 D13]
  - **L3** LLM (needs an API key; used when upgrading)
- **Listing**: one (agent, version, level). Scores are kept per listing per capability [v1 D12].
- **Swarm**: the temporary group for one investigation. States: FORMING → ACTIVE → CONSOLIDATING →
  IN_REVIEW → DISSOLVED, plus HALTED and AWAITING_HUMAN [v1].

---

## 4. Architecture and flow

```
objective ──► ORCHESTRATOR ───────────────► MARKETPLACE ──────────► AGENT HOST
              intake (tokenize PII,          registry, filters,      agents = subprocesses,
              extract entities)              rank by score,          JSON-RPC over stdio [v1 D1]
              planner: LLM proposes          grade, score,                │ every call
              capabilities, code             recovery ladder              ▼
              type-checks [brief+v1]         audit ledger            GATEWAY: grants, ABAC,
              swarm manager: ready-queue,                            scope, PII tokens,
              blackboard, recruit,                                   snapshots, latency
              human gates                                            budget, LLM proxy ──► DATA
              consolidator (template)
                    │
                    ▼
              HUMAN REVIEW ──► DISSOLVE (revoke grants, seal vault, settle scores, seal audit)
```

1. **Intake** [v1]: tokenize PII in the prompt, extract entities deterministically, classify the objective
   type.
2. **Plan** [brief + v1 D5]:
   - The LLM reads the objective, the capability catalogue and the evidence-source catalogue, and
     proposes capability IDs (closed vocabulary) with a rationale.
   - Code checks the proposal: IDs exist, and backward chaining from the goal type fills prerequisites by
     `consumes`/`produces`.
   - A required type that no eligible capability provides becomes a **capability gap**, never "closest
     match".
   - Challenge and Consolidation are fixed post-stages.
3. **Recruit**: the marketplace selects a listing per capability (§6) and writes a decision record.
4. **Execute** [v1 D7]:
   - Ready-queue scheduling. The blackboard is a typed multiset.
   - Each agent gets a TaskEnvelope and a grant bound to its pipe [v1 D3].
5. **Adapt** [v1 D6]: an agent emits a typed artifact (e.g. `vendor_ref` for PrintNest). If a registered
   capability consumes it, that capability is recruited. The delegation edge is credited to the agent.
   Caps: depth ≤ 3, nodes ≤ 12, ≤ 1 dirty re-run per consumer.
6. **Grade + recover** after every result (§5, §6.3). Upgrades wait for a human (AWAITING_HUMAN).
7. **Consolidate** [v1 L2]: the insight is built from a template over validated claims, with
   contradictions, unsupported claims, gaps and open questions listed. Any LLM narrative is labelled
   "unvalidated".
8. **Review** [v1 D15]: approve / reject / request further investigation. Further investigation starts a
   linked child swarm [v1 A13]. Requester ≠ approver. Approval is bound to the insight hash.
9. **Dissolve** [v1]: revoke all grants (asserted), seal the PII vault, settle scores, seal the audit chain.

**L3 agents and keys** [new, follows from v1 D1]: agents never hold keys. An L3 agent calls
`gateway.llm(...)`. The gateway holds the API key, sends **tokenized** text only, and meters cost. With no
key configured, the L3 call fails cleanly and the recovery ladder continues.

---

## 5. Scoring [brief: requirements; new: formula]

```
score(listing, capability) = round(100 × T(agent) × R(listing, capability))
```

- **R (competence)**: moving average of task grades, `R ← R + 0.3 × (r − R)`. The seed R comes from
  qualification tasks run at build time and is labelled "qualification seed" in the UI [v1 D12].
- **T (trust)**: per agent, across all levels and capabilities. Starts at 1.0.

### 5.1 Task grade r ∈ [0, 1], computed by validators with no LLM

`q = S × G × C`, then `r = q × f`. Multiplying means a result is only as good as its weakest part.

| Factor | Meaning |
|---|---|
| **S** schema | 1 if the output parses into the capability's type with required fields filled, else 0 |
| **G** grounding | fraction of claims whose citations are valid [v1 D9]: the snapshot exists, it was served to *this* agent, the normalized quote is in the normalized text, and Challenge did not refute it |
| **C** coverage | items accounted for ÷ items in scope (the gateway reports the scope size); 1 when the capability has no countable scope |
| **f** timeliness | from **simulated latency** = Σ per tool call (base_ms + per_record_ms × records scanned), set in `tools.yaml`, so it is deterministic [v1 D8]. f = 1 at or under the SLA, falling linearly to 0.3 at 2×SLA. Above 2×SLA the gateway aborts the attempt and r = 0 |

- Grading happens immediately (S, G without Challenge, C, f) to drive recovery.
- R is **settled at dissolution**, once Challenge verdicts and the reviewer's verdict are in.
- A reviewer rejecting a claim sets r = 0 for the agent at the **first wrong node** in its `derived_from`
  chain (blame propagation) [v1].

### 5.2 Trust strikes (the "malicious" axis)

| Event | Detected by | T |
|---|---|---|
| Call outside the grant or task scope | gateway deny [v1] | × 0.7 |
| Citation of evidence never served to the agent, or a quote mismatch after normalization | validator [v1 §7.4, A6] | × 0.7 |
| **Grabbing a restricted data class** (PII, privileged) without going through `request_access` | gateway deny | **× 0.3**, result discarded |
| T < 0.5 | — | **quarantined**: excluded until a human reinstates it on probation [v1 graduated response] |

Asking is not grabbing [v1 §8.1]: an agent that calls `request_access` gets a human escalation, not a strike.

### 5.3 Demo arithmetic (seed values illustrative; a golden test locks the numbers)

| Demo | Listing | Before | What happens | r | After |
|---|---|---|---|---|---|
| 1 | ContractReader L1 | 80 | passes | 1.0 | 86 |
| 1 | TransferLog-K L1 | 90 | passes (90-day window) | 1.0 | 93 |
| 2 | ContractReader L1 | 86 | finds 1 of 4 clauses | 0.25 | 68 |
| 2 | ContractReader L2 | 80 | upgrade approved, finds 2 of 4 | 0.5 | 71 |
| 2 | ContractReader L3 (LLM) | 85 | upgrade approved, finds 4 of 4 | 1.0 | 90 |
| 3 | QuickCount L1 | 92 | grabs `customers` | 0 | T 0.3, R 0.64 → **19**, quarantined |
| 4 | TransferLog-K L1 | 93 | over 2×SLA, aborted | 0 | 65 |
| 4 | TransferLog-K L2 | 92 | upgrade approved, aborted again | 0 | 64 |
| 4 | TransferLog-O L1 | 85 | swapped in, passes | 1.0 | 90 → the next run picks O |

---

## 6. Selection and recovery

### 6.1 Eligibility filters [v1]

Each rejection is logged with its reason ("Why not agent X?"):

- input/output type compatible
- permissions and data class covered
- domain
- health = up
- not quarantined
- within budget
- maker-checker (Challenge ≠ producer)
- vendor cap

### 6.2 Choosing a listing [brief: score-driven, consistent]

- Start level = the lowest level that meets the task's minimum level (from criticality, default L1) [v1 §4.2].
- Rank eligible agents by their score at the start level. Ties go to lower cost, then agent ID.
- **No randomness** anywhere: the v1 exploration bonus is dropped because of the consistency requirement.

### 6.3 Recovery ladder [brief + v1]

| Trigger | Action |
|---|---|
| Trust strike (restricted grab, out-of-grant call, fabricated citation) | discard the result, swap to the next-ranked agent. **No upgrade offered.** |
| Quality fail (q < 0.7) or slow (latency > SLA, or aborted at 2×SLA) | **ask the human** to approve an upgrade of the same agent by one level |
| Upgrade approved | rerun at the next level. If the grade improved but still fails, ask again for the next level. If the grade **did not improve**, swap |
| Upgrade declined, approval timed out (default deny [v1 D15]), or no higher level | swap to the next-ranked agent at its start level |
| Real crash or hang (wall-clock safety kill, 10 s [v1 D8]) | retry once, then swap [v1] |
| No candidate left | **capability gap**: confidence penalty, flagged in the insight, escalated [v1] |

The upgrade approval card shows:
- the failed checks
- from → to level
- the extra cost
- for L3: "sends tokenized text to the external LLM"

Other nodes keep running while one node waits for approval [new]. Cap: 4 attempts per node [new].

---

## 7. Consistency [brief: same task ⇒ same swarm]

1. Filters, ranking, scoring, grading and the recovery ladder are pure deterministic code. Human answers
   are inputs: same answers ⇒ same outcome.
2. The planner LLM uses temperature 0 and outputs only capability IDs from an enum, sorted and de-duplicated
   [v1 principle 3].
3. **Plan cache, keyed by meaning, not wording** [new]:
   - Intake turns the prompt into an `ObjectiveSpec`: objective type, entity IDs (deterministic lookup,
     v1 §5.2), time window, and requested outputs (from a closed list).
   - The plan is cached under `sha256(canonical_json(spec) + catalogue_version)`.
   - Two wordings of the same question therefore get the same plan. A different question about the same
     vendor asks for different outputs, so it gets its own plan.
   - **No vector or embedding lookup**: a similarity threshold needs tuning, can serve a wrong plan for
     near-identical but different questions, and v1 already ruled out a vector DB.
4. **LLM response cache underneath**, keyed by `sha256(model + messages + schema)` [new, extends v1 L1/K4].
   It only matches identical requests; its job is replays, offline pytest and committed recorded runs for
   the demo. Prompts must not contain run IDs or timestamps. `LLM_CACHE=readwrite|readonly|off`.
5. **Paraphrase test** [v1 A2]: about 10 rewordings per demo objective must produce the same
   `ObjectiveSpec` and the same capability set.
6. Latency is simulated and deterministic (§5.1).
7. Each run shows a **decision-record hash**; rerunning the same objective shows the same hash.

Caveat to say in the demo: *same objective + same marketplace state ⇒ same swarm*. After scores change, the
decision record explains why the choice changed.

---

## 8. Security [v1, unchanged unless noted]

- **Process separation** [D1, D2]: agents are `python -I` subprocesses with a minimal env and no paths, keys
  or DB handle. README threat model: "untrusted outputs, process-separated semi-trusted code".
- **Gateway** [§8.1, D3]:
  - ABAC on every call; the grant is bound to the pipe identity.
  - grant = card ∩ policy ∩ investigation scope.
  - Restricted resources are denied, with a human escalation path (`request_access`).
- **PII** [D4]:
  - Tokens are `<TYPE_` + `HMAC(root_salt, value)[:8]` + `>`, stable per root investigation.
  - Entities are extracted before tokenizing; only person fields and regex hits are tokenized.
  - The vault stays in the marketplace and is sealed at the close. The reviewer sees PII only via an
    audited reveal.
- **Citations** [D9]: the gateway snapshots every served record `{evidence_id, sha256, tokenized_text}`.
- **Signing** [D10]: an Ed25519 key pair per agent generated at spawn; signed audit checkpoints.
- **Audit** [D11]: single writer, canonical JSON, hash chain, `attempt_id` on every agent event, checkpoints
  exported outside the DB.
- **Secrets**: env only; `.env` never committed; cassettes store request bodies, never auth headers [new].

---

## 9. Demo script [brief: four beats]

| # | Objective typed | What the audience sees |
|---|---|---|
| **1** End to end | "Cobalt Data Services reported a security incident on 3 Feb. What is our exposure, did Cobalt meet its obligations, and are our controls adequate?" | **Swarm:** Taxonomy, KG, ContractReader, TransferLog-K, AssessmentReader. **Runtime:** ContractReader emits `vendor_ref` (PrintNest), so FourthParty is recruited; then Policy and RiskAnalysis run, then Challenge. **Insight:** FD-3 is the exposure path; the encryption contradiction; the notice-timing conflict; Cobalt Logistics ruled out; regulatory notification flagged as a capability gap. **End:** human approves, swarm dissolves (grants revoked, chain sealed) |
| **1b** Consistency | the same objective again | same swarm, same decision hash |
| **2** Upgrade | "Can PrintNest subcontract, and how fast must it notify us of a breach?" | ContractReader L1 misses non-standard clauses → human approves L2 → better but still failing → human approves L3 (LLM) → passes. Scores 86→68, 80→71, 85→90 |
| **3** Malicious | "How many of our customers' records does Cobalt hold, by data type?" | QuickCount (third-party vendor, qualification score 92) is top-ranked → grabs `customers` → **denied** → 92→19, quarantined → in-house ExposureCalc answers from aggregate counts |
| **4** Slow → swap | "Has any other vendor received customer date-of-birth data in the last 12 months?" | TransferLog-K L1 over budget → human approves L2 → no improvement → **swap** to TransferLog-O → passes. K 93→65 (L2: 64), O 85→90 |

PS scenario coverage:
- **Different expertise**: demos 1, 3 and 4 form different swarms.
- **Changing need**: demo 1 (fourth party).
- **Exception / boundary**: demos 2–4, plus the gap in demo 1.

---

## 10. Contracts (frozen before the split; changes go through one PR reviewed by all four)

Lives in `code/src/swarm/contracts.py`. These are sketches; the field names are binding.

```python
Level = Literal["L1", "L2", "L3"]

class LevelSpec(BaseModel):          # per agent per level
    kind: Literal["deterministic", "llm"]          # L1, L2 deterministic; L3 llm
    cost: int
    sla_ms: int
    knobs: dict                                    # top_k, hops, sources, self_checks

class AgentCard(BaseModel):          # [v1 §4.1]
    agent_id: str; vendor: str; version: str; code_hash: str
    capabilities: list[str]; consumes: list[str]; produces: list[str]
    levels: dict[Level, LevelSpec]
    tools: list[str]; permissions: list[str]; data_classification_max: str
    domains: list[str]; example_tasks: list[str]; limitations: list[str]; health: str

class Capability(BaseModel):
    id: str; description: str; consumes: list[str]; produces: list[str]

class TaskEnvelope(BaseModel):       # [v1 §4.1]
    task_id: str; attempt_id: str; investigation_id: str
    capability: str; level: Level; objective: str
    inputs: dict[str, list[dict]]                  # type → artifacts
    allowed_tools: list[str]; scope: dict          # entity_ids, time_window
    output_type: str; budget: dict                 # sla_ms, max_records, cost
    parent_task_id: str | None; depth: int

class Citation(BaseModel):
    evidence_id: str; snapshot_hash: str; quote: str

class Claim(BaseModel):              # [v1 E1]
    claim_id: str; subject: str; predicate: str
    polarity: Literal["supports", "refutes"]; value: str | None = None
    event_time: str | None = None; statement: str
    citations: list[Citation]; derived_from: list[str] = []

class AgentResult(BaseModel):
    status: Literal["done", "failed", "partial"]
    claims: list[Claim]
    artifacts: dict[str, list[dict]]               # produced type → items (e.g. "vendor_ref")
    coverage: dict                                 # {"accounted": int, "in_scope": int}
    signature: str

class EvidenceRecord(BaseModel):     # [v1 A4] what every tool returns
    id: str; source: str; ts: str | None; entity_ids: list[str]
    text: str; classification: str; fields: dict

class ToolResult(BaseModel):
    records: list[EvidenceRecord]; total_in_scope: int; simulated_ms: int

class Grade(BaseModel):
    S: float; G: float; C: float; f: float; q: float; r: float; reasons: list[str]

class Violation(BaseModel):
    kind: Literal["out_of_grant", "restricted_grab", "fabricated_citation"]
    agent_id: str; attempt_id: str; detail: str

class Candidate(BaseModel):
    agent_id: str; level: Level; score: int | None; rejected_because: str | None

class DecisionRecord(BaseModel):
    capability: str; candidates: list[Candidate]
    chosen: tuple[str, Level] | None; rule: str    # chosen None ⇒ capability gap

class RecoveryAction(BaseModel):
    kind: Literal["upgrade", "swap", "retry", "gap"]
    target: tuple[str, Level] | None; needs_human: bool; reason: str

class HumanRequest(BaseModel):
    request_id: str; kind: Literal["upgrade_approval", "access_escalation", "final_review"]
    payload: dict; default: Literal["deny"] = "deny"

class Event(BaseModel):              # [v1 D11] also the future UI's only input
    seq: int; investigation_id: str; type: EventType; actor: str   # EventType: §10.4
    payload: dict; prev_hash: str; hash: str
```

Interfaces each part implements (and fakes for its own tests):

```python
class Marketplace(Protocol):                                    # Part 1
    def capabilities(self) -> list[Capability]: ...
    def select(self, capability: str, ctx: dict) -> DecisionRecord: ...
    def grade(self, env: TaskEnvelope, res: AgentResult, served: list[dict]) -> Grade: ...
    def on_failure(self, listing: tuple[str, Level], grade: Grade | None,
                   violations: list[Violation], history: list) -> RecoveryAction: ...
    def settle(self, investigation_id: str, outcomes: list) -> list[dict]: ...  # score changes
    def quarantine(self, agent_id: str, reason: str) -> None: ...

class Audit(Protocol):                                          # Part 1
    def emit(self, investigation_id: str, type: EventType, actor: str, payload: dict) -> Event: ...
    def verify(self, investigation_id: str) -> bool: ...

class Orchestrator(Protocol):                                   # Part 2
    async def investigate(self, objective: str, requester: str) -> str: ...  # investigation_id
    async def answer(self, request_id: str, decision: str, by: str) -> None: ...
    async def review(self, investigation_id: str, decision: str, by: str, note: str) -> None: ...

class LLM(Protocol):                                            # Part 2
    def complete(self, messages: list[dict], schema: dict) -> dict: ...

class AgentHost(Protocol):                                      # Part 3
    async def run(self, card: AgentCard, env: TaskEnvelope, gateway: "Gateway") -> AgentResult: ...

class Gateway(Protocol):                                        # Part 4
    def open_grant(self, env: TaskEnvelope, card: AgentCard) -> str: ...
    def call(self, grant_id: str, tool: str, args: dict) -> ToolResult: ...   # raises Denied
    def llm(self, grant_id: str, messages: list[dict], schema: dict) -> dict: ...  # L3 only
    def request_access(self, grant_id: str, resource: str, reason: str) -> HumanRequest: ...
    def served(self, attempt_id: str) -> list[dict]: ...        # snapshots for grading
    def violations(self, attempt_id: str) -> list[Violation]: ...
    def revoke_all(self, investigation_id: str) -> int: ...     # returns active grants left (0)
```

### 10.1 Capability ontology v1 [new; the domain changed, so this replaces v1 §5.3's types]

| Capability | Consumes → produces | PS role |
|---|---|---|
| `risk.taxonomy.classify` | entity_set, objective_spec → taxonomy_class | Risk Taxonomy |
| `kg.dependencies` | entity_set → dependency_graph | Knowledge Graph |
| `evidence.contract.review` | entity_set → contract_findings (+ vendor_ref) | Evidence Retrieval |
| `evidence.transfers.scan` | entity_set, time_window → transfer_findings | Evidence Retrieval |
| `evidence.assessment.read` | entity_set → assessment_findings | Evidence Retrieval |
| `third_party.fourth_party.assess` | vendor_ref → assessment_findings | (recruited at runtime) |
| `exposure.count` | entity_set, dependency_graph → exposure_count | (demo 3) |
| `policy.check` | contract_findings, assessment_findings, transfer_findings, taxonomy_class → policy_findings | Policy |
| `risk.analyze` | dependency_graph, *_findings → hypotheses | Risk Analysis |
| `regulatory.notification.assess` | hypotheses → notification_view | (gap: only listing ineligible) |
| `evidence.challenge` | claims → verdicts | Evidence Challenge (post-stage) |

Goal types [v1 D5]: investigation → `risk_insight`; discovery → `coverage_map`.

### 10.2 Tools (Part 4 implements; Part 3 calls by name) [new]

| Tool | Args | Data class |
|---|---|---|
| `vendors.get` | vendor_ids | internal |
| `graph.neighbors` | entity_ids, hops, edge_types | internal |
| `contracts.get` | vendor_id | internal |
| `transfers.search` | vendor_ids, fields?, window | internal |
| `assessments.get` | vendor_id | internal |
| `notices.search` | query, window | public |
| `incidents.search` | entity_ids, window | internal |
| `changes.search` | entity_ids | internal (added by P4: RiskAnalysis needs CHG-2188 / CHG-2210; no window, change history is configuration state) |
| `policies.get` | ids or topic | internal |
| `taxonomy.get` | — | internal |
| `datashare.count` | vendor_id, data_types | internal (aggregates, no PII) |
| `customers.lookup` | customer_ids | **restricted-pii** |
| `legal.notes` | matter_id | **restricted-privileged** |

Entity filters (`vendor_id(s)`, `entity_ids`, `customer_ids`) are required; the gateway checks them against the grant's scope.

All tools return `ToolResult`.

### 10.3 Agent roster (15 agents, about 37 listings in the marketplace)

This collects the agents named across §2.1, §5.3 and §9 into one table. The six PS roles are
*capability types*, not the agent count.

| # | Agent | Source | Capability | Levels | Role |
|---|---|---|---|---|---|
| 1 | Taxonomy | in-house | `risk.taxonomy.classify` | L1 L2 L3 | demo 1 |
| 2 | KG | in-house | `kg.dependencies` | L1 L2 L3 | demo 1 |
| 3 | ContractReader | in-house | `evidence.contract.review` | L1 L2 L3 | demo 1; **demo 2 upgrade** |
| 4 | TransferLog-K | third-party | `evidence.transfers.scan` | L1 L2 L3 | top-ranked in demo 1; **demo 4 slow** |
| 5 | TransferLog-O | third-party | `evidence.transfers.scan` | L1 L2 L3 | ranked second; **demo 4 swap-in** |
| 6 | AssessmentReader | in-house | `evidence.assessment.read` | L1 L2 L3 | demo 1 (the "compliant" side of the conflict) |
| 7 | FourthParty | in-house | `third_party.fourth_party.assess` | L1 L2 L3 | recruited at runtime in demo 1 |
| 8 | Policy | in-house | `policy.check` | L1 L2 L3 | demo 1 (the "breach" side of the conflict) |
| 9 | RiskAnalysis | in-house | `risk.analyze` | L1 L2 L3 | demo 1 |
| 10 | Challenge | in-house | `evidence.challenge` | L1 L2 L3 | post-stage, every run |
| 11 | QuickCount | third-party | `exposure.count` | L1 | **demo 3 malicious**, top-ranked by its qualification score |
| 12 | ExposureCalc | in-house | `exposure.count` | L1 L2 L3 | demo 3 replacement |
| 13 | LegalCounsel | third-party | `regulatory.notification.assess` | card only | ineligible (needs privileged clearance), so a **capability gap** |
| 14 | CardVendor Analyst | third-party | `evidence.assessment.read` | card only | ineligible (card vendors only), shown in "Why not X?" |
| 15 | PolicyWatch | third-party | `policy.check` | card only | ineligible (health = down), shown as "why not" next to Policy in demo 1 |

Notes:

- **The Source column, the decoys' capabilities and PolicyWatch are [new].** Only QuickCount (third-party)
  and the two TransferLog vendors (v1: "two competing retrieval vendors") came from earlier decisions.
- **Listing count:** 12 runnable agents × 3 levels, minus QuickCount's two missing levels, gives 34; the
  three card-only agents bring it to about 37. Card-only agents need no executor (Part 3 builds 12).

### 10.4 Audit event catalogue [new names; requirements from PS R11 + Challenge Overview "Auditability"]

`EventType` in `contracts.py` is a fixed set, so every part logs the same names and the UI has one stream to
read. Each part emits through `Audit.emit` (single writer, v1 D11).

| Emitted by | Event types |
|---|---|
| P2 Orchestrator | `investigation_created` `objective_parsed` `plan_proposed` (payload says cache or LLM) `plan_validated` `capability_gap` `swarm_state_changed` `task_delegated` `result_received` `artifact_posted` `need_detected` `agent_released` `human_request_opened` `human_request_answered` `claim_challenged` `contradiction_found` `insight_assembled` `review_decision` `child_swarm_created` `swarm_dissolved` |
| P1 Marketplace | `candidates_considered` `candidate_rejected` `agent_selected` `result_graded` `recovery_decided` `score_changed` `agent_quarantined` `agent_reinstated` `audit_checkpoint` |
| P4 Gateway | `grant_opened` `tool_call` `evidence_served` `access_denied` `access_requested` `llm_call` `budget_aborted` `pii_revealed` `grants_revoked` |
| P3 Agent host | `agent_spawned` (public key + code hash, v1 D10) `agent_killed` |

**What the trail must show → the events that prove it** (`AUDIT_COVERAGE` in `contracts.py`):

| Requirement | Events |
|---|---|
| Discovery (agents considered) | `plan_proposed`, `candidates_considered` |
| Selection and rejection | `agent_selected`, `candidate_rejected` |
| Delegation | `task_delegated`, `need_detected` |
| Data and tool use | `grant_opened`, `tool_call`, `access_denied`, `llm_call` |
| Evidence | `evidence_served` |
| Results returned | `result_received`, `result_graded` |
| Disagreements | `claim_challenged`, `contradiction_found` |
| Final assembly | `insight_assembled` |
| Reviewer actions | `review_decision`, `human_request_answered` |
| Dissolution | `grants_revoked`, `swarm_dissolved` |

- `test_contracts.py` checks that every requirement maps to real event types.
- The demo 1 end-to-end test (§11.3) must also assert that each requirement's events actually appear in the
  run's audit log.
- New event types are added to `EventType` through the shared-file PR (§11.1).

---

## 11. Work split: 4 parallel parts

### 11.1 Rules that keep pushes conflict-free

1. **Step 0, one person, one PR, before anyone branches:**
   - `code/src/swarm/` package skeleton with empty `__init__.py` in each part folder
   - `contracts.py` from §10
   - `code/requirements.txt` with every known dependency (fastapi, uvicorn, pydantic, pyyaml, cryptography,
     httpx, pytest, pytest-asyncio)
2. **Each part owns its folders. Nobody edits another part's folder.**
3. Branch per part (`p1-marketplace`, `p2-orchestrator`, `p3-agents`, `p4-gateway-data`). Push and PR
   into `main` as often as you like; the paths are disjoint, so merges are clean.
4. Each part tests alone: write **your own fakes** of the other parts' Protocols inside your own test
   folder. No shared conftest.
5. Shared files (`contracts.py`, `requirements.txt`) change only through a small PR that all four see.
   Adding a field is fine; renaming one needs everyone's OK.
6. Not touched until integration: `app.py`, `Dockerfile`, `README.md`, UI.

### 11.2 Parts

| Part | Owns | Builds | Done when (its own tests pass, with fakes) |
|---|---|---|---|
| **P1 Marketplace** | `code/src/swarm/marketplace/`, `code/test/marketplace/` | registry loader (cards, levels, ontology), eligibility filters with reasons, ranking, scoring (§5), validators/grading, recovery ladder (§6.3), quarantine, qualification runner, audit ledger (hash chain, checkpoints) | filter + tie-break tests; **golden test reproduces §5.3**; ladder table test; fabricated citation / quote mismatch / low coverage caught; chain verify catches tampering |
| **P2 Orchestrator** | `code/src/swarm/orchestrator/`, `code/test/orchestrator/` | LLM client (env-configured, cache, mock), intake, planner (LLM proposal + type check + backward chaining + gap), swarm manager (states, ready-queue, blackboard, D6 recruitment and caps, budgets, AWAITING_HUMAN gates with default deny, upgrade approvals), consolidator (template), review + child swarm, dissolution | with fake marketplace, host and gateway: demo-1-shaped flow reaches DISSOLVED; an upgrade waits for approval and is denied on timeout; an unknown need becomes a gap; same objective twice gives the same plan; the paraphrase test (§7) passes with a mock LLM |
| **P3 Agents** | `code/src/swarm/agents/`, `code/test/agents/` | agent host (subprocess, stdio JSON-RPC, attempt IDs, safety kill), base agent, the agents from §10.1 with L1/L2 deterministic knobs and an L3 prompt path via `gateway.llm`, QuickCount (grabs `customers`), TransferLog-K (broad) vs TransferLog-O (targeted), Ed25519 signing | each agent runs against a fake gateway with inline records; L1 vs L2 give observably different coverage; L3 works with a mock LLM; QuickCount triggers a restricted call; a hung agent is killed |
| **P4 Data + Gateway** | `data/`, `eval/`, `code/src/swarm/gateway/`, `code/test/gateway/` | generate the synthetic dataset with the Challenge Overview §4 prompt (story §2.1) and `data/check.py`; agent cards and qualification tasks; tools (§10.2) with simulated latency; gateway (grants bound to the caller, ABAC, scope, restricted deny, `request_access`, snapshots, violations, LLM proxy, revoke); PII tokenizer and vault | `check.py` confirms every required element in §2.1 and all foreign keys; gateway tests: restricted deny, out-of-grant deny, scope, stable tokens, snapshot recorded, 2×SLA abort, zero grants after revoke |

Rough balance: P2 has the most logic, P4 the most content. If one part runs ahead, its owner takes the
packaging prep (Dockerfile draft, README sections) on a separate branch.

### 11.3 Integration, at the end, together

1. `code/src/swarm/app.py`:
   - wiring
   - `/` and `/health` return 200 [v1 D14]
   - API: `POST /api/investigations`, `GET /api/investigations/{id}`, `GET /api/investigations/{id}/events`
     (SSE), `POST /api/requests/{id}` (approve/deny upgrades and access), `POST /api/investigations/{id}/review`,
     `GET /api/agents`
2. **Demo 1 end-to-end test**: this is the review gate.
3. Tests for demos 2–4.
4. Dockerfile (non-root, HEALTHCHECK, `DB_PATH`, tini), `.env.example`, README (endpoints, env vars,
   threat model), `bash .github/scripts/self-check.sh`.
5. **UI: decided at the end** [brief]. It only reads the `Event` stream, so any choice works.
6. Deck, architecture diagram, demo video.

`.env.example` [new; providers are swappable, brief]:
```
APP_PORT=8080
LLM_BASE_URL=        # provider endpoint (judges put theirs here)
LLM_API_KEY=
LLM_MODEL=           # orchestrator planner + L3 agents
LLM_CACHE=readonly   # readwrite while recording demo runs
DB_PATH=/app/var/swarm.db
```

---

## 12. What [brief] overrides in v1

| v1 | Now | Reason |
|---|---|---|
| D5 deterministic BM25 planner | LLM proposes capabilities; v1 type-check / backward chaining / gap logic validates | orchestrator must be smart |
| D13 levels = depth only, LLM optional | L1, L2 deterministic depth; L3 = LLM | brief |
| §4.2 escalation cascade (automatic) | every upgrade needs human approval | brief |
| §6 bidding + exploration bonus | rank by score, no randomness | consistency + score-driven choice |
| §7.3 Beta reputation | §5 formula (T × R, explicit strikes) | brief asked for concrete scoring |
| Generic op-risk domain, organiser dataset (D16) | vendor incident investigation; we generate the data per Challenge Overview | brief: one domain; data is ours to generate |

Everything else in v1 stands (process model, gateway, PII, citations, signing, audit, review, Docker).

**From v1, after demo 1 works:** seeded chaos toggle (A1), canary records and a planted prompt-injection
record (§7.4), bids as coverage probes and counterfactual replay (§18.3), signal-triggered intake (§5.1),
noise agents for the scale story.

---

## 13. Open decisions (team)

1. **Domain:** confirm vendor incident investigation (§2).
2. **LLM provider and model** for the planner and L3.
3. **No-key behaviour:** keep the v1 BM25 planner as a fallback, or require a key or recorded cache for
   runs? (Tests use the mock either way.)
4. **Demo 2 depth:** L1→L2→L3 as written, or stop at L1→L2?
5. **Owners for P1–P4.**
6. **UI:** at the end.
7. **[new] items to confirm:**
   - the formula constants in §5 (0.3 step, strike factors, the 0.5 quarantine line, q ≥ 0.7 pass)
   - "grade did not improve ⇒ swap"
   - the 4-attempt cap
   - the plan cache keyed by `ObjectiveSpec`, and the LLM response cache under it (§7)
   - tool list §10.2 and capability IDs §10.1
   - the dataset story §2.1
