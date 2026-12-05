import { toast } from "sonner"

export const API_BASE = import.meta.env.VITE_API_URL ?? ""

export const EVENT_TYPES = [
  "investigation_created", "objective_parsed", "plan_proposed", "plan_validated", "capability_gap",
  "swarm_state_changed", "task_delegated", "result_received", "artifact_posted", "need_detected",
  "agent_released", "human_request_opened", "human_request_answered", "claim_challenged",
  "contradiction_found", "insight_assembled", "review_decision", "child_swarm_created", "swarm_dissolved",
  "candidates_considered", "candidate_rejected", "agent_selected", "result_graded", "recovery_decided",
  "score_changed", "agent_quarantined", "agent_reinstated", "audit_checkpoint",
  "grant_opened", "tool_call", "evidence_served", "access_denied", "access_requested", "llm_call",
  "budget_aborted", "pii_revealed", "grants_revoked",
  "agent_spawned", "agent_killed",
] as const

export type EventType = (typeof EVENT_TYPES)[number]

export type SwarmState =
  | "FORMING" | "ACTIVE" | "AWAITING_HUMAN" | "CONSOLIDATING" | "IN_REVIEW" | "DISSOLVED" | "HALTED"

export type NodeState = "PENDING" | "RUNNING" | "WAITING_HUMAN" | "DONE" | "GAP" | "FAILED"

export type Listing = [string, string]

export interface SwarmEvent {
  seq: number
  investigation_id: string
  type: EventType
  actor: string
  payload: Record<string, unknown>
  prev_hash: string
  hash: string
}

export interface InvestigationNode {
  capability: string
  state: NodeState
  origin: "required" | "prerequisite" | "runtime" | "post_stage"
  chain: Listing[]
  final: Listing | null
  reason: string
}

export interface HumanRequest {
  request_id: string
  kind: "upgrade_approval" | "access_escalation" | "final_review" | string
  payload: Record<string, any>
  default: "deny"
}

export interface Plan {
  capabilities?: string[]
  rationale?: string
  source?: string
  rejected_ids?: string[]
  gaps?: Array<Record<string, unknown>>
  [k: string]: unknown
}

export interface Investigation {
  investigation_id: string
  state: SwarmState
  requester: string
  parent_id: string | null
  children: string[]
  objective: string
  spec: Record<string, unknown> | null
  plan: Plan | null
  nodes: InvestigationNode[]
  open_requests: HumanRequest[]
  insight: Record<string, unknown> | null
  insight_markdown: string | null
  insight_hash: string | null
  decision_hash: string | null
  verdict: string | null
  error: string | null
  scope_entities: string[]
  audit_verified: boolean
  sealed: boolean
  consistency_check: boolean
}

export interface AgentRow {
  capability: string
  agent_id: string
  level: string
  trust: number
  competence: number
  competence_label: string
  score: number
  cost: number
  health: string
  quarantined: boolean
}

export interface Info {
  service: string
  domain: string
  as_of: string
  demo_users: { requester: string; reviewer: string }
  example_objectives: Record<string, string>
}

export interface Health {
  status: string
  llm_configured: boolean
  llm_available: boolean
}

class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: init?.body ? { "content-type": "application/json", ...init?.headers } : init?.headers,
  })
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const body = await res.json()
      if (typeof body?.detail === "string") detail = body.detail
      else if (Array.isArray(body?.detail)) detail = body.detail.map((d: any) => d.msg ?? String(d)).join("; ")
    } catch {
      /* body was not json */
    }
    throw new ApiError(res.status, detail)
  }
  return res.json() as Promise<T>
}

export function reportError(e: unknown, fallback: string) {
  const message = e instanceof ApiError ? e.message : e instanceof Error ? e.message : fallback
  toast.error(fallback, { description: message })
}

export const api = {
  info: () => request<Info>("/api/info"),
  health: () => request<Health>("/health"),
  agents: () => request<AgentRow[]>("/api/agents"),
  investigation: (id: string) => request<Investigation>(`/api/investigations/${id}`),
  create: (objective: string, requester?: string) =>
    request<{ investigation_id: string }>("/api/investigations", {
      method: "POST",
      body: JSON.stringify(requester ? { objective, requester } : { objective }),
    }),
  review: (
    id: string,
    body: {
      decision: "approve" | "reject" | "further"
      by: string
      note?: string
      rejected_claims?: string[]
      insight_hash?: string | null
    },
  ) =>
    request<{ investigation_id: string; decision: string; child_id: string | null }>(
      `/api/investigations/${id}/review`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  answer: (requestId: string, decision: "approve" | "deny", by: string) =>
    request<{ request_id: string; decision: string }>(`/api/requests/${encodeURIComponent(requestId)}`, {
      method: "POST",
      body: JSON.stringify({ decision, by }),
    }),
}

export const eventsUrl = (id: string) => `${API_BASE}/api/investigations/${id}/events`
