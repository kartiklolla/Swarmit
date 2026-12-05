import type {
  AgentRow, EventType, HumanRequest, Investigation, InvestigationNode, Listing, SwarmEvent, SwarmState,
} from "@/lib/api"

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
  /** Only played when the human answered this way; undefined plays always. */
  branch?: "approve" | "deny"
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
  frames: MockFrame[] = []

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
    opts: { hold?: number; actor?: string; branch?: MockFrame["branch"]; awaits?: string } = {},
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
    if (type === "insight_assembled") this.insightHash = hash
    this.frames.push({
      event,
      investigation: this.snapshot(),
      agents: scoreboard(this.trust, this.competence),
      hold: opts.hold ?? 420,
      branch: opts.branch,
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
        capabilities: [...this.nodes.keys()],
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
      insight: null,
      insight_markdown: null,
      insight_hash: this.insightHash,
      decision_hash: "96fe6391b0c7a42d5e18",
      verdict: null,
      error: null,
      scope_entities: ["V-07"],
      audit_verified: true,
      sealed: this.state === "DISSOLVED",
      consistency_check: false,
    }
  }
}

const RULE = "round(100 × trust × competence), then lower level cost, then agent_id"

function build(): MockFrame[] {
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

  s.emit("plan_validated", { capabilities: picks.map((p) => p[0]), gaps: [] }, { actor: "planner" })
  s.setState("ACTIVE")

  const alsoRan: Record<string, Array<[string, string, number]>> = {
    "evidence.assessment.read": [["assessment-reader", "L2", 86], ["assessment-reader", "L3", 88]],
    "exposure.count": [["exposure-calc", "L1", 84]],
    "evidence.contract.review": [["contract-reader", "L2", 80], ["contract-reader", "L3", 85]],
    "risk.taxonomy.classify": [["taxonomy", "L2", 86], ["taxonomy", "L3", 88]],
    "kg.dependencies": [["kg", "L2", 88], ["kg", "L3", 88]],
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
  s.emit("human_request_answered", {
    request_id: HR1, decision: "approve", by: "reviewer.raj",
  }, { hold: 420, branch: "approve" })
  s.chain("evidence.contract.review", ["contract-reader", "L2"])
  s.node("evidence.contract.review", { state: "PENDING" })
  s.emit("agent_selected", {
    capability: "evidence.contract.review", agent_id: "contract-reader", level: "L2", score: 80,
    competence_label: "qualification seed", rule: RULE, decision_hash: "96fe6391b0c7a42d5e18",
  }, { actor: "marketplace", hold: 620, branch: "approve" })
  s.node("evidence.contract.review", { state: "RUNNING" })
  s.emit("task_delegated", {
    capability: "evidence.contract.review", agent_id: "contract-reader", level: "L2",
  }, { hold: 700, branch: "approve" })
  s.grade("contract-reader", "L2", 0.86)
  s.node("evidence.contract.review", { state: "DONE", final: ["contract-reader", "L2"] })
  s.emit("result_graded", {
    capability: "evidence.contract.review", agent_id: "contract-reader", level: "L2",
    grade: { S: 1, G: 1, C: 1, f: 1, q: 1, r: 1 },
  }, { actor: "marketplace", hold: 400, branch: "approve" })
  s.emit("score_changed", {
    kind: "competence", agent_id: "contract-reader", level: "L2",
    capability: "evidence.contract.review", score_before: 80, score_after: 86, r: 1,
    reasons: ["L2 found all 4 required clauses"],
  }, { actor: "marketplace", hold: 560, branch: "approve" })

  s.emit("human_request_answered", {
    request_id: HR1, decision: "deny", by: "reviewer.raj",
  }, { hold: 420, branch: "deny" })
  s.emit("recovery_decided", {
    capability: "evidence.contract.review", listing: ["contract-reader", "L1"], trigger: "quality",
    action: "accept_partial", target: null, needs_human: false, attempt: 2,
    reason: "upgrade declined: keep the L1 result and mark the gaps",
  }, { actor: "marketplace", hold: 420, branch: "deny" })
  s.node("evidence.contract.review", { state: "DONE", final: ["contract-reader", "L1"] })
  s.emit("result_received", {
    capability: "evidence.contract.review", agent_id: "contract-reader", level: "L1", partial: true,
  }, { hold: 560, branch: "deny" })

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
  s.emit("claim_challenged", {
    claim_id: "exposure-calc:2f006a0180be", by: "challenge", verdict: "unchallenged",
  }, { hold: 480 })
  s.setState("IN_REVIEW")
  s.emit("insight_assembled", {
    findings: 7, hypotheses: 2, contradictions: 0, gaps: 1, confidence: 0.82,
  }, { hold: 900 })
  s.emit("grants_revoked", { count: 6 }, { actor: "gateway", hold: 420 })
  s.setState("DISSOLVED")
  s.emit("swarm_dissolved", { reason: "review opened; all grants revoked" }, { hold: 420 })
  s.emit("audit_checkpoint", { verified: true, events: 48 }, { actor: "marketplace", hold: 0 })

  return s.frames
}

export const MOCK_FRAMES = build()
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
