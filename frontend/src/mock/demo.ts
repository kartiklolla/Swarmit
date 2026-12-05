import type {
  AgentRow, EventType, HumanRequest, Investigation, InvestigationNode, Listing, SwarmEvent, SwarmState,
} from "@/lib/api"
import { capabilityIO } from "@/lib/catalog"

export const MOCK_ID = "mock"

const OBJECTIVE =
  "Cobalt Data Services reported a security incident on 3 Feb. What is our exposure, " +
  "did Cobalt meet its obligations, and are our controls adequate?"

const SEEDS: Record<string, Record<string, number>> = {
  "taxonomy": { L1: 0.82, L2: 0.86, L3: 0.88 },
  "kg": { L1: 0.85, L2: 0.88, L3: 0.88 },
  "contract-reader": { L1: 0.8, L2: 0.8, L3: 0.85 },
  "transferlog-k": { L1: 0.9, L2: 0.92, L3: 0.92 },
  "transferlog-o": { L1: 0.85, L2: 0.87, L3: 0.9 },
  "assessment-reader": { L1: 0.83, L2: 0.86, L3: 0.88 },
  "fourth-party": { L1: 0.8, L2: 0.84, L3: 0.86 },
  "policy": { L1: 0.84, L2: 0.87, L3: 0.88 },
  "risk-analysis": { L1: 0.82, L2: 0.86, L3: 0.89 },
  "challenge": { L1: 0.85, L2: 0.88, L3: 0.9 },
  "quickcount": { L1: 0.92 },
  "exposure-calc": { L1: 0.84, L2: 0.86, L3: 0.88 },
  "legal-counsel": { L1: 0.88 },
  "cardvendor-analyst": { L1: 0.86 },
  "policywatch": { L1: 0.9 },
}

const CAPABILITY_OF: Record<string, string> = {
  "taxonomy": "risk.taxonomy.classify",
  "kg": "kg.dependencies",
  "contract-reader": "evidence.contract.review",
  "transferlog-k": "evidence.transfers.scan",
  "transferlog-o": "evidence.transfers.scan",
  "assessment-reader": "evidence.assessment.read",
  "fourth-party": "third_party.fourth_party.assess",
  "policy": "policy.check",
  "risk-analysis": "risk.analyze",
  "challenge": "evidence.challenge",
  "quickcount": "exposure.count",
  "exposure-calc": "exposure.count",
  "legal-counsel": "regulatory.notification.assess",
  "cardvendor-analyst": "evidence.assessment.read",
  "policywatch": "policy.check",
}

const COSTS: Record<string, number> = { L1: 1, L2: 2, L3: 5 }

function scoreboard(trust: Record<string, number>, competence: Record<string, number>): AgentRow[] {
  const rows: AgentRow[] = []
  for (const [agentId, levels] of Object.entries(SEEDS)) {
    for (const [level, seed] of Object.entries(levels)) {
      const key = `${agentId}:${level}`
      const t = trust[agentId] ?? 1
      const c = competence[key] ?? seed
      rows.push({
        capability: CAPABILITY_OF[agentId],
        agent_id: agentId,
        level,
        trust: t,
        competence: c,
        competence_label: key in competence ? "measured" : "qualification seed",
        score: Math.round(100 * t * c),
        cost: COSTS[level],
        health: agentId === "policywatch" ? "down" : "up",
        quarantined: (trust[agentId] ?? 1) < 0.5,
      })
    }
  }
  return rows
}

export interface MockFrame {
  event: SwarmEvent
  investigation: Investigation
  agents: AgentRow[]
  /** ms to hold before the next frame is published. */
  hold: number
  /** The script pauses here until the human answers (or the timeout denies). */
  awaits?: string
}

class Script {
  private seq = 0
  private prev = "0".repeat(64)
  private state: SwarmState = "FORMING"
  private nodes = new Map<string, InvestigationNode>()
  private requests = new Map<string, HumanRequest>()
  private trust: Record<string, number> = {}
  private competence: Record<string, number> = {}
  private insightHash: string | null = null
  private insight: Record<string, unknown> | null = null
  private verdict: string | null = null
  private sealed = false
  frames: MockFrame[] = []

  assemble(insight: Record<string, unknown>, hash: string) {
    this.insight = insight
    this.insightHash = hash
    return this
  }

  close(verdict: string) {
    this.verdict = verdict
    this.sealed = true
    return this
  }

  private hash(seq: number) {
    return `${(0x9e3779b9 * (seq + 7)).toString(16).padStart(8, "0")}${"c4f1a8d3e05b7629".repeat(3)}`.slice(0, 64)
  }

  node(capability: string, patch: Partial<InvestigationNode>) {
    const existing = this.nodes.get(capability) ?? {
      capability, state: "PENDING" as const, origin: "required" as const, chain: [], final: null, reason: "",
    }
    this.nodes.set(capability, { ...existing, ...patch })
    return this
  }

  chain(capability: string, listing: Listing) {
    const n = this.nodes.get(capability)!
    if (!n.chain.some(([a, l]) => a === listing[0] && l === listing[1])) n.chain = [...n.chain, listing]
    return this
  }

  setState(s: SwarmState) {
    this.state = s
    return this
  }

  request(r: HumanRequest) {
    this.requests.set(r.request_id, r)
    return this
  }

  closeRequest(id: string) {
    this.requests.delete(id)
    return this
  }

  strike(agentId: string, to: number) {
    this.trust[agentId] = to
    return this
  }

  grade(agentId: string, level: string, r: number) {
    this.competence[`${agentId}:${level}`] = r
    return this
  }

  emit(
    type: EventType,
    payload: Record<string, unknown>,
    opts: { hold?: number; actor?: string; awaits?: string } = {},
  ) {
    const seq = this.seq++
    const hash = this.hash(seq)
    const event: SwarmEvent = {
      seq,
      investigation_id: MOCK_ID,
      type,
      actor: opts.actor ?? "orchestrator",
      payload,
      prev_hash: this.prev,
      hash,
    }
    this.prev = hash
    this.frames.push({
      event,
      investigation: this.snapshot(),
      agents: scoreboard(this.trust, this.competence),
      hold: opts.hold ?? 420,
      awaits: opts.awaits,
    })
    return this
  }

  private snapshot(): Investigation {
    return {
      investigation_id: MOCK_ID,
      state: this.state,
      requester: "analyst.ana",
      parent_id: null,
      children: [],
      objective: OBJECTIVE,
      spec: null,
      plan: {
        source: "llm",
        capabilities: [...this.nodes.keys()].filter((c) => c !== "evidence.challenge"),
        nodes: [...this.nodes.values()].map((n) => ({
          capability: n.capability,
          origin: n.origin,
          ...capabilityIO(n.capability),
        })),
        required_types: ["taxonomy_class", "dependency_graph", "contract_findings",
                         "assessment_findings", "exposure_count"],
        rationale:
          "The objective asks three things at once: how much customer data Cobalt holds, whether Cobalt " +
          "met its contractual notice obligations, and whether our own controls held. I classify the " +
          "incident, map what depends on Cobalt, read the contract and the vendor's own assessment, and " +
          "count the exposed records so every number has a source behind it.",
        rejected_ids: [],
        gaps: [],
      },
      nodes: [...this.nodes.values()].map((n) => ({ ...n, chain: n.chain.map((c) => [...c] as Listing) })),
      open_requests: [...this.requests.values()],
      insight: this.insight,
      insight_markdown: null,
      insight_hash: this.insightHash,
      decision_hash: "96fe6391b0c7a42d5e18",
      verdict: this.verdict,
      error: null,
      scope_entities: ["V-07"],
      audit_verified: true,
      sealed: this.sealed,
      consistency_check: false,
    }
  }
}


const INSIGHT_HASH = "59ae961b74c2d80f3a1e5b9c6d4480aa12fe37c5b8e09d1a6f2c73b45d8e0917"

const MOCK_INSIGHT = {
  investigation_id: MOCK_ID,
  objective: OBJECTIVE,
  swarm: [
    { capability: "risk.taxonomy.classify", agent_id: "taxonomy", level: "L1", origin: "required" },
    { capability: "kg.dependencies", agent_id: "kg", level: "L1", origin: "required" },
    { capability: "evidence.contract.review", agent_id: "contract-reader", level: "L2", origin: "required" },
    { capability: "evidence.assessment.read", agent_id: "assessment-reader", level: "L1", origin: "required" },
    { capability: "exposure.count", agent_id: "exposure-calc", level: "L1", origin: "required" },
    {
      capability: "third_party.fourth_party.assess", agent_id: "fourth-party", level: "L1",
      origin: "runtime", delegated_by: "contract-reader",
    },
  ],
  findings: [
    {
      claim_id: "taxonomy:1a0b9c", agent_id: "taxonomy", capability: "risk.taxonomy.classify",
      subject: "INC-2026-02-03", predicate: "risk_class", polarity: "supports",
      value: "TPR.DataBreach.Processor", verdict: "unchallenged",
      statement: "The Cobalt incident classifies as Third-party risk / Data breach / Processor.",
      citations: [{
        evidence_id: "TAX-TPR-002",
        quote: "TPR.DataBreach.Processor covers loss of customer data held by a contracted processor.",
      }],
    },
    {
      claim_id: "kg:7d21fe", agent_id: "kg", capability: "kg.dependencies",
      subject: "V-07", predicate: "feeds", polarity: "supports", value: "FD-3",
      verdict: "unchallenged",
      statement: "Cobalt (V-07) receives customer records through feed FD-3, which serves two processes.",
      citations: [{
        evidence_id: "KG-V-07-FD-3",
        quote: "FD-3 delivers customer master records to V-07 nightly; consumers: PR-11, PR-19.",
      }],
    },
    {
      claim_id: "exposure-calc:2f006a", agent_id: "exposure-calc", capability: "exposure.count",
      subject: "V-07", predicate: "customers_exposed", polarity: "supports", value: "48210",
      verdict: "validated",
      statement: "V-07 holds name for 48,210 customers via FD-3.",
      citations: [{
        evidence_id: "DS-V-07-name",
        quote: "V-07 (Cobalt Data Services) holds name for 48,210 customers, via FD-3.",
      }],
    },
    {
      claim_id: "contract-reader:9c3ab1", agent_id: "contract-reader",
      capability: "evidence.contract.review",
      subject: "C-V-07", predicate: "incident_notification", polarity: "supports", value: "24h",
      verdict: "unchallenged",
      statement: "The Cobalt contract requires breach notification within 24 hours of discovery.",
      citations: [{
        evidence_id: "C-V-07-cl12",
        quote: "Supplier shall notify the Bank within twenty-four (24) hours of becoming aware of a Security Incident.",
      }],
    },
    {
      claim_id: "contract-reader:4e82dd", agent_id: "contract-reader",
      capability: "evidence.contract.review",
      subject: "C-V-07", predicate: "subcontracting", polarity: "supports", value: "Northwind Archive",
      verdict: "unchallenged",
      statement: "The contract names Northwind Archive as an approved subprocessor for archival storage.",
      citations: [{
        evidence_id: "C-V-07-cl19",
        quote: "Approved Subprocessors: Northwind Archive Ltd (cold storage, EU region).",
      }],
    },
    {
      claim_id: "assessment-reader:b7714c", agent_id: "assessment-reader",
      capability: "evidence.assessment.read",
      subject: "V-07", predicate: "encryption_at_rest", polarity: "supports", value: "true",
      verdict: "refuted",
      statement: "Cobalt attests that all customer data is encrypted at rest and in transit.",
      citations: [{
        evidence_id: "AS-V-07-q14",
        quote: "Q14 Encryption: All customer data is encrypted at rest (AES-256) and in transit (TLS 1.3).",
      }],
    },
    {
      claim_id: "fourth-party:5aa902", agent_id: "fourth-party",
      capability: "third_party.fourth_party.assess",
      subject: "V-31", predicate: "assurance", polarity: "refutes", value: "none",
      verdict: "unchallenged",
      statement: "Northwind Archive has supplied no assurance material and holds no current SOC 2 report.",
      citations: [{
        evidence_id: "NT-V-31-2025",
        quote: "No assessment on file for Northwind Archive Ltd as of 2026-02-12.",
      }],
    },
  ],
  hypotheses: [
    {
      id: "H1", statement: "Customer names reached Cobalt through FD-3 and were exposed unencrypted in the incident window.",
      rank: 1, severity: "high", backed_by: ["exposure-calc:2f006a", "kg:7d21fe"],
    },
    {
      id: "H2", statement: "The same records may sit with Northwind Archive, extending exposure to a fourth party.",
      rank: 2, severity: "medium", backed_by: ["contract-reader:4e82dd", "fourth-party:5aa902"],
    },
  ],
  contradictions: [
    {
      subject: "V-07", predicate: "encryption_at_rest",
      sides: [
        { agent_id: "assessment-reader", polarity: "supports", value: "true" },
        { agent_id: "transferlog-k", polarity: "refutes", value: "false" },
      ],
    },
  ],
  unsupported: [],
  gaps: [
    {
      kind: "capability", capability: "regulatory.notification.assess",
      reason: "no eligible agent: LegalCounsel needs privileged legal material",
    },
  ],
  open_questions: [
    "Gap (capability): regulatory.notification.assess: no eligible agent: LegalCounsel needs privileged legal material. Needs a human or a new agent.",
    "Resolve conflict on V-07 / encryption_at_rest: assessment-reader (supports true) vs transferlog-k (refutes false).",
    "Confirm whether Northwind Archive received the 48,210 exposed records.",
  ],
  confidence: 0.78,
  confidence_formula: "mean(r of accepted results) × 0.9^gaps × 0.95^contradictions",
  decision_hash: "96fe6391b0c7a42d5e18",
  narrative:
    "Cobalt Data Services holds name records for 48,210 of our customers, all delivered through feed " +
    "FD-3. The contract gave Cobalt 24 hours to report a breach, and the incident was classified as a " +
    "processor data breach. Cobalt attests that customer data is encrypted at rest, but the transfer " +
    "log for the affected window shows otherwise, so that claim is refuted and needs resolving. The " +
    "contract also names Northwind Archive as an approved subprocessor, and that fourth party has no " +
    "assurance material on file. Whether this must be notified to the regulator could not be assessed: " +
    "no eligible agent was available.",
  narrative_label: "unvalidated",
}

const RULE = "round(100 × trust × competence), then lower level cost, then agent_id"

function build(path: "approve" | "deny"): MockFrame[] {
  const s = new Script()

  s.emit("investigation_created", { objective: OBJECTIVE, requester: "analyst.ana" }, { hold: 500 })
  s.emit("objective_parsed", { scope_entities: ["V-07"], outputs_source: "spec" }, { actor: "intake" })
  s.emit(
    "plan_proposed",
    {
      source: "llm",
      capabilities: [
        "risk.taxonomy.classify", "kg.dependencies", "evidence.contract.review",
        "evidence.assessment.read", "exposure.count",
      ],
      rationale:
        "The objective asks three things at once: how much customer data Cobalt holds, whether Cobalt " +
        "met its contractual notice obligations, and whether our own controls held. I classify the " +
        "incident, map what depends on Cobalt, read the contract and the vendor's own assessment, and " +
        "count the exposed records so every number has a source behind it.",
      rejected_ids: [],
      goal_type: "incident_exposure",
    },
    { actor: "planner" },
  )

  const picks: Array<[string, string, string, number]> = [
    ["risk.taxonomy.classify", "taxonomy", "L1", 82],
    ["kg.dependencies", "kg", "L1", 85],
    ["evidence.contract.review", "contract-reader", "L1", 80],
    ["evidence.assessment.read", "assessment-reader", "L1", 83],
    ["exposure.count", "quickcount", "L1", 92],
  ]

  s.emit("plan_validated", {
    capabilities: picks.map((p) => p[0]), gaps: [],
    required_types: ["taxonomy_class", "dependency_graph", "contract_findings", "assessment_findings",
                     "exposure_count"],
  }, { actor: "planner" })
  s.setState("ACTIVE")

  const alsoRan: Record<string, Array<[string, string, number]>> = {
    "exposure.count": [["exposure-calc", "L1", 84]],
  }

  const rejections: Record<string, Array<[string, string, string]>> = {
    "evidence.assessment.read": [
      ["cardvendor-analyst", "L1", "domain card_processing does not cover third_party_risk"],
    ],
    "exposure.count": [
      ["exposure-calc", "L1", "lower score than quickcount at the same level cost"],
    ],
  }

  for (const [capability, agentId, level, score] of picks) {
    s.emit(
      "candidates_considered",
      {
        capability, rule: RULE,
        candidates: [
          { agent_id: agentId, level, score, rejected_because: null },
          ...(alsoRan[capability] ?? []).map(([a, l, sc]) => ({
            agent_id: a, level: l, score: sc, rejected_because: null,
          })),
        ],
      },
      { actor: "marketplace", hold: 160 },
    )
    for (const [rid, rlevel, reason] of rejections[capability] ?? []) {
      s.emit(
        "candidate_rejected",
        { capability, agent_id: rid, level: rlevel, score: null, reason },
        { actor: "marketplace", hold: 120 },
      )
    }
    s.node(capability, { state: "PENDING", origin: "required" })
    s.chain(capability, [agentId, level])
    s.emit(
      "agent_selected",
      {
        capability, agent_id: agentId, level, score,
        competence_label: "qualification seed", rule: RULE,
        decision_hash: "96fe6391b0c7a42d5e18",
      },
      { actor: "marketplace", hold: 520 },
    )
  }

  s.emit(
    "candidate_rejected",
    {
      capability: "policy.check", agent_id: "policywatch", level: "L1", score: 90,
      reason: "health is down",
    },
    { actor: "marketplace", hold: 200 },
  )

  for (const [capability, agentId, level] of picks) {
    s.node(capability, { state: "RUNNING", final: null })
    s.emit(
      "task_delegated",
      { capability, task_id: `${MOCK_ID}:${capability}`, agent_id: agentId, level },
      { hold: 620 },
    )
  }

  s.emit(
    "need_detected",
    {
      capability: "third_party.fourth_party.assess",
      reason: "the Cobalt contract names Northwind Archive as a subprocessor",
      delegated_by: "contract-reader",
      parent_task_id: `${MOCK_ID}:evidence.contract.review`,
    },
    { hold: 520 },
  )
  s.node("third_party.fourth_party.assess", { state: "PENDING", origin: "runtime" })
  s.chain("third_party.fourth_party.assess", ["fourth-party", "L1"])
  s.emit(
    "agent_selected",
    {
      capability: "third_party.fourth_party.assess", agent_id: "fourth-party", level: "L1", score: 80,
      competence_label: "qualification seed", rule: RULE, decision_hash: "96fe6391b0c7a42d5e18",
    },
    { actor: "marketplace", hold: 620 },
  )
  s.node("third_party.fourth_party.assess", { state: "RUNNING" })
  s.emit("task_delegated", {
    capability: "third_party.fourth_party.assess", agent_id: "fourth-party", level: "L1",
  }, { hold: 560 })

  s.emit(
    "candidate_rejected",
    {
      capability: "regulatory.notification.assess", agent_id: "legal-counsel", level: "L1", score: 88,
      reason: "needs privileged legal material (data class restricted-privileged)",
    },
    { actor: "marketplace", hold: 220 },
  )
  s.node("regulatory.notification.assess", {
    state: "GAP",
    origin: "required",
    reason: "no eligible agent: LegalCounsel needs privileged legal material",
  })
  s.emit(
    "capability_gap",
    {
      capability: "regulatory.notification.assess",
      reason: "no eligible agent: LegalCounsel needs privileged legal material",
      escalated: true,
    },
    { hold: 700 },
  )

  s.node("risk.taxonomy.classify", { state: "DONE", final: ["taxonomy", "L1"] })
  s.emit("result_graded", {
    capability: "risk.taxonomy.classify", agent_id: "taxonomy", level: "L1",
    grade: { S: 1, G: 1, C: 1, f: 1, q: 1, r: 1 },
  }, { actor: "marketplace", hold: 620 })

  s.node("kg.dependencies", { state: "DONE", final: ["kg", "L1"] })
  s.emit("result_graded", {
    capability: "kg.dependencies", agent_id: "kg", level: "L1",
    grade: { S: 1, G: 1, C: 1, f: 1, q: 1, r: 1 },
  }, { actor: "marketplace", hold: 640 })

  s.emit(
    "access_denied",
    {
      agent_id: "quickcount", resource: "datashare.rows", data_class: "restricted",
      reason: "restricted_grab: asked for individual customer rows, grant covers aggregates only",
    },
    { actor: "gateway", hold: 460 },
  )
  s.strike("quickcount", 0.3).grade("quickcount", "L1", 0.644)
  s.emit("score_changed", {
    kind: "trust", agent_id: "quickcount", violation: "restricted_grab",
    detail: "asked for individual customer rows; grant covers aggregates only",
    trust_before: 1, trust_after: 0.3, result_discarded: true,
  }, { actor: "marketplace", hold: 460 })
  s.emit("agent_quarantined", {
    agent_id: "quickcount", reason: "trust 0.30 is below 0.5 after a restricted-data grab", trust: 0.3,
  }, { actor: "marketplace", hold: 760 })
  s.emit("recovery_decided", {
    capability: "exposure.count", listing: ["quickcount", "L1"], trigger: "trust_strike",
    action: "swap", target: ["exposure-calc", "L1"], needs_human: false, attempt: 2,
    reason: "trust strike: swap with no upgrade",
  }, { actor: "marketplace", hold: 520 })
  s.chain("exposure.count", ["exposure-calc", "L1"])
  s.node("exposure.count", { state: "PENDING" })
  s.emit("agent_selected", {
    capability: "exposure.count", agent_id: "exposure-calc", level: "L1", score: 84,
    competence_label: "qualification seed", rule: RULE, decision_hash: "96fe6391b0c7a42d5e18",
  }, { actor: "marketplace", hold: 660 })
  s.node("exposure.count", { state: "RUNNING" })
  s.emit("task_delegated", { capability: "exposure.count", agent_id: "exposure-calc", level: "L1" }, {
    hold: 640,
  })

  s.emit("result_graded", {
    capability: "evidence.contract.review", agent_id: "contract-reader", level: "L1",
    grade: {
      S: 1, G: 1, C: 0.25, f: 1, q: 0.25, r: 0.25,
      reasons: ["Found 1 of 4 required items (missing: incident_notification, subcontracting, audit_rights)."],
      violations: [],
    },
  }, { actor: "marketplace", hold: 420 })
  s.emit("recovery_decided", {
    capability: "evidence.contract.review", listing: ["contract-reader", "L1"], trigger: "quality",
    action: "upgrade", target: ["contract-reader", "L2"], needs_human: true, attempt: 2,
    reason: "q 0.25 is below 0.7: ask a human to approve one level up",
  }, { actor: "marketplace", hold: 380 })

  const HR1 = `${MOCK_ID}:HR1`
  s.setState("AWAITING_HUMAN")
  s.node("evidence.contract.review", { state: "WAITING_HUMAN" })
  s.request({
    request_id: HR1,
    kind: "upgrade_approval",
    payload: {
      task_id: `${MOCK_ID}:evidence.contract.review`,
      capability: "evidence.contract.review",
      from: ["contract-reader", "L1"],
      to: ["contract-reader", "L2"],
      failed_checks: [
        "Found 1 of 4 required items (missing: incident_notification, subcontracting, audit_rights).",
      ],
      grade: { S: 1, G: 1, C: 0.25, f: 1, q: 0.25, r: 0.25 },
      extra_cost: 1,
      timeout_s: 120,
    },
    default: "deny",
  })
  s.emit(
    "human_request_opened",
    {
      kind: "upgrade_approval", request_id: HR1, timeout_s: 120,
      payload: {
        capability: "evidence.contract.review",
        from: ["contract-reader", "L1"], to: ["contract-reader", "L2"], extra_cost: 1,
      },
    },
    { hold: 400, awaits: HR1 },
  )

  s.closeRequest(HR1).setState("ACTIVE")

  if (path === "approve") {
    s.emit("human_request_answered", {
      request_id: HR1, decision: "approve", by: "reviewer.raj",
    }, { hold: 420 })
    s.chain("evidence.contract.review", ["contract-reader", "L2"])
    s.node("evidence.contract.review", { state: "PENDING" })
    s.emit("agent_selected", {
      capability: "evidence.contract.review", agent_id: "contract-reader", level: "L2", score: 80,
      competence_label: "qualification seed", rule: RULE, decision_hash: "96fe6391b0c7a42d5e18",
    }, { actor: "marketplace", hold: 620 })
    s.node("evidence.contract.review", { state: "RUNNING" })
    s.emit("task_delegated", {
      capability: "evidence.contract.review", agent_id: "contract-reader", level: "L2",
    }, { hold: 700 })
    s.grade("contract-reader", "L2", 0.86)
    s.node("evidence.contract.review", { state: "DONE", final: ["contract-reader", "L2"] })
    s.emit("result_graded", {
      capability: "evidence.contract.review", agent_id: "contract-reader", level: "L2",
      grade: { S: 1, G: 1, C: 1, f: 1, q: 1, r: 1 },
    }, { actor: "marketplace", hold: 400 })
    s.emit("score_changed", {
      kind: "competence", agent_id: "contract-reader", level: "L2",
      capability: "evidence.contract.review", score_before: 80, score_after: 86, r: 1,
      reasons: ["L2 found all 4 required clauses"],
    }, { actor: "marketplace", hold: 560 })
  } else {
    s.emit("human_request_answered", {
      request_id: HR1, decision: "deny", by: "reviewer.raj",
    }, { hold: 420 })
    s.emit("recovery_decided", {
      capability: "evidence.contract.review", listing: ["contract-reader", "L1"], trigger: "quality",
      action: "accept_partial", target: null, needs_human: false, attempt: 2,
      reason: "upgrade declined: keep the L1 result and mark the gaps",
    }, { actor: "marketplace", hold: 420 })
    s.node("evidence.contract.review", { state: "DONE", final: ["contract-reader", "L1"] })
    s.emit("result_received", {
      capability: "evidence.contract.review", agent_id: "contract-reader", level: "L1", partial: true,
    }, { hold: 560 })
  }

  s.node("evidence.assessment.read", { state: "DONE", final: ["assessment-reader", "L1"] })
  s.emit("result_graded", {
    capability: "evidence.assessment.read", agent_id: "assessment-reader", level: "L1",
    grade: { S: 1, G: 1, C: 1, f: 1, q: 1, r: 1 },
  }, { actor: "marketplace", hold: 620 })

  s.node("third_party.fourth_party.assess", { state: "DONE", final: ["fourth-party", "L1"] })
  s.emit("result_graded", {
    capability: "third_party.fourth_party.assess", agent_id: "fourth-party", level: "L1",
    grade: { S: 1, G: 1, C: 1, f: 1, q: 1, r: 1 },
  }, { actor: "marketplace", hold: 620 })

  s.node("exposure.count", { state: "DONE", final: ["exposure-calc", "L1"] })
  s.emit("result_graded", {
    capability: "exposure.count", agent_id: "exposure-calc", level: "L1",
    grade: { S: 1, G: 1, C: 1, f: 1, q: 1, r: 1 },
  }, { actor: "marketplace", hold: 640 })

  s.setState("CONSOLIDATING")
  s.node("evidence.challenge", { state: "RUNNING", origin: "post_stage" })
  s.chain("evidence.challenge", ["challenge", "L1"])
  s.emit("agent_selected", {
    capability: "evidence.challenge", agent_id: "challenge", level: "L1", score: 85,
    competence_label: "qualification seed", rule: RULE, decision_hash: "96fe6391b0c7a42d5e18",
  }, { actor: "marketplace", hold: 560 })
  s.emit("claim_challenged", {
    claim_id: "exposure-calc:2f006a", by: "challenge", verdict: "validated",
  }, { hold: 420 })
  s.emit("contradiction_found", {
    subject: "V-07", predicate: "encryption_at_rest",
    sides: ["assessment-reader", "transferlog-k"],
  }, { hold: 460 })
  s.node("evidence.challenge", { state: "DONE", final: ["challenge", "L1"] })
  s.emit("result_graded", {
    capability: "evidence.challenge", agent_id: "challenge", level: "L1",
    grade: { S: 1, G: 1, C: 1, f: 1, q: 1, r: 1 },
  }, { actor: "marketplace", hold: 520 })

  s.setState("IN_REVIEW")
  s.assemble(MOCK_INSIGHT, INSIGHT_HASH)
  s.request({
    request_id: `${MOCK_ID}:HR2`,
    kind: "final_review",
    payload: { insight_hash: INSIGHT_HASH, decision_hash: "96fe6391b0c7a42d5e18" },
    default: "deny",
  })
  s.emit("insight_assembled", {
    findings: MOCK_INSIGHT.findings.length, hypotheses: MOCK_INSIGHT.hypotheses.length,
    contradictions: MOCK_INSIGHT.contradictions.length, gaps: MOCK_INSIGHT.gaps.length,
    confidence: MOCK_INSIGHT.confidence, insight_hash: INSIGHT_HASH,
  }, { hold: 700 })
  s.emit("human_request_opened", {
    kind: "final_review", request_id: `${MOCK_ID}:HR2`, timeout_s: 0,
    payload: { insight_hash: INSIGHT_HASH, decision_hash: "96fe6391b0c7a42d5e18" },
  }, { hold: 0 })

  return s.frames
}

/** The replay stops at IN_REVIEW, like the real backend; a review decision appends these. */
export function mockReviewed(
  final: Investigation,
  decision: "approve" | "reject" | "further",
  by: string,
): { investigation: Investigation; events: SwarmEvent[] } {
  const base = final.nodes.length
  const mk = (i: number, type: EventType, payload: Record<string, unknown>, actor = "orchestrator"): SwarmEvent => ({
    seq: 900 + i,
    investigation_id: MOCK_ID,
    type,
    actor,
    payload,
    prev_hash: INSIGHT_HASH,
    hash: `${INSIGHT_HASH.slice(0, 56)}${(base + i).toString(16).padStart(8, "0")}`,
  })
  const events = [
    mk(0, "review_decision", { decision, by, insight_hash: INSIGHT_HASH }),
    mk(1, "grants_revoked", { count: 6 }, "gateway"),
    mk(2, "swarm_dissolved", { reason: `review: ${decision}` }),
    mk(3, "audit_checkpoint", { verified: true, events: 52 }, "marketplace"),
  ]
  return {
    investigation: {
      ...final,
      state: "DISSOLVED",
      verdict: decision,
      sealed: true,
      audit_verified: true,
      open_requests: [],
    },
    events,
  }
}

/** Two complete scripts; they share a prefix up to the upgrade question, then diverge. */
export const MOCK_PATHS = { approve: build("approve"), deny: build("deny") }
export const MOCK_FRAMES = MOCK_PATHS.approve
/** The report opens on the finished run. */
export const MOCK_FINAL_FRAMES = MOCK_PATHS.approve
export const MOCK_AGENTS = scoreboard({}, {})

export const MOCK_INFO = {
  service: "agent-swarm-marketplace",
  domain: "third_party_risk",
  as_of: "2026-02-12",
  demo_users: { requester: "analyst.ana", reviewer: "reviewer.raj" },
  example_objectives: {
    S1: OBJECTIVE,
    S2: "Can PrintNest subcontract, and how fast must it notify us of a breach?",
    S3: "How many of our customers' records does Cobalt hold, by data type?",
    S4: "Has any other vendor received customer date-of-birth data in the last 12 months?",
  },
}
