import type { AgentRow, Investigation, InvestigationNode, Listing, SwarmEvent } from "./api"

export const COLUMNS = ["bazaar", "picked", "working", "needs", "done"] as const
export type ColumnId = (typeof COLUMNS)[number]

export const COLUMN_META: Record<ColumnId, { name: string; dot: string }> = {
  bazaar: { name: "Bazaar", dot: "var(--state-idle)" },
  picked: { name: "Picked", dot: "var(--muted-foreground)" },
  working: { name: "Working", dot: "var(--state-run)" },
  needs: { name: "Needs you", dot: "var(--state-wait)" },
  done: { name: "Done", dot: "var(--state-done)" },
}

const NODE_COLUMN: Record<InvestigationNode["state"], ColumnId> = {
  PENDING: "picked",
  RUNNING: "working",
  WAITING_HUMAN: "needs",
  DONE: "done",
  FAILED: "done",
  GAP: "needs",
}

export type CardKind = "agent" | "gap"

export interface BoardCard {
  id: string
  kind: CardKind
  column: ColumnId
  agentId: string
  capability: string | null
  level: string | null
  score: number | null
  trust: number
  quarantined: boolean
  health: string
  competenceLabel: string | null
  origin: InvestigationNode["origin"] | null
  nodeState: InvestigationNode["state"] | null
  swappedOut: boolean
  rejectedReason: string | null
  gapReason: string | null
  /** Every level this agent lists, for the L1/L2/L3 pips. */
  levels: string[]
  llmLevels: string[]
}

export interface Derived {
  cards: BoardCard[]
  byColumn: Record<ColumnId, BoardCard[]>
}

/** Levels an agent offers, from its scoreboard rows. L3 is always the LLM level. */
function levelIndex(rows: AgentRow[]) {
  const levels = new Map<string, Set<string>>()
  for (const r of rows) {
    if (!levels.has(r.agent_id)) levels.set(r.agent_id, new Set())
    levels.get(r.agent_id)!.add(r.level)
  }
  return levels
}

function pickRow(rows: AgentRow[], agentId: string, capability: string | null, level: string | null) {
  const mine = rows.filter((r) => r.agent_id === agentId)
  if (!mine.length) return null
  const byCap = capability ? mine.filter((r) => r.capability === capability) : mine
  const pool = byCap.length ? byCap : mine
  if (level) {
    const exact = pool.find((r) => r.level === level)
    if (exact) return exact
  }
  return pool.slice().sort((a, b) => a.level.localeCompare(b.level))[0]
}

/**
 * The board's true layout: one card per agent plus a ghost card per GAP node.
 *
 * A node's agent is `final`, else the last entry of `chain`, else the most recent
 * `agent_selected` for that capability. Agents that appear in a chain but are not
 * the node's current agent were swapped out and go back to the Bazaar.
 */
export function deriveBoard(
  agents: AgentRow[],
  investigation: Investigation | null,
  events: SwarmEvent[],
): Derived {
  const levels = levelIndex(agents)
  const rejected = new Map<string, string>()
  const selectedByCapability = new Map<string, Listing>()

  for (const e of events) {
    if (e.type === "candidate_rejected") {
      const agentId = e.payload.agent_id as string
      const reason = e.payload.reason as string
      if (agentId && reason && !rejected.has(agentId)) rejected.set(agentId, reason)
    }
    if (e.type === "agent_selected") {
      selectedByCapability.set(e.payload.capability as string, [
        e.payload.agent_id as string,
        e.payload.level as string,
      ])
    }
  }

  const placed = new Map<string, BoardCard>()
  const gaps: BoardCard[] = []
  const swappedOut = new Set<string>()

  const base = (agentId: string, capability: string | null, level: string | null): BoardCard => {
    const row = pickRow(agents, agentId, capability, level)
    const agentLevels = [...(levels.get(agentId) ?? new Set([level ?? "L1"]))].sort()
    return {
      id: agentId,
      kind: "agent",
      column: "bazaar",
      agentId,
      capability: capability ?? row?.capability ?? null,
      level: level ?? row?.level ?? null,
      score: row?.score ?? null,
      trust: row?.trust ?? 1,
      quarantined: row?.quarantined ?? false,
      health: row?.health ?? "up",
      competenceLabel: row?.competence_label ?? null,
      origin: null,
      nodeState: null,
      swappedOut: false,
      rejectedReason: rejected.get(agentId) ?? null,
      gapReason: null,
      levels: agentLevels.length ? agentLevels : ["L1"],
      llmLevels: agentLevels.filter((l) => l === "L3"),
    }
  }

  for (const node of investigation?.nodes ?? []) {
    if (node.state === "GAP") {
      gaps.push({
        ...base("", node.capability, null),
        id: `gap:${node.capability}`,
        kind: "gap",
        column: "needs",
        agentId: "",
        origin: node.origin,
        nodeState: "GAP",
        gapReason: node.reason || "No eligible agent",
        levels: [],
      })
      continue
    }
    const current: Listing | undefined =
      node.final ?? node.chain.at(-1) ?? selectedByCapability.get(node.capability)
    if (!current) continue
    const [agentId, level] = current
    placed.set(agentId, {
      ...base(agentId, node.capability, level),
      column: NODE_COLUMN[node.state],
      origin: node.origin,
      nodeState: node.state,
    })
    for (const [chainAgent] of node.chain) {
      if (chainAgent !== agentId) swappedOut.add(chainAgent)
    }
  }

  const allIds = new Set<string>([...agents.map((a) => a.agent_id), ...placed.keys()])
  const cards: BoardCard[] = []
  for (const agentId of [...allIds].sort()) {
    const card = placed.get(agentId)
    if (card) {
      cards.push(card)
      continue
    }
    cards.push({ ...base(agentId, null, null), swappedOut: swappedOut.has(agentId) })
  }
  cards.push(...gaps)

  const byColumn = Object.fromEntries(COLUMNS.map((c) => [c, [] as BoardCard[]])) as Record<
    ColumnId,
    BoardCard[]
  >
  for (const card of cards) byColumn[card.column].push(card)
  return { cards, byColumn }
}

export function cardVisualState(card: BoardCard) {
  if (card.kind === "gap") return "gap" as const
  if (card.quarantined) return "quarantined" as const
  if (card.nodeState === "FAILED") return "failed" as const
  if (card.nodeState === "DONE") return "done" as const
  if (card.nodeState === "WAITING_HUMAN") return "waiting" as const
  if (card.nodeState === "RUNNING") return "running" as const
  if (card.nodeState === "PENDING") return "picked" as const
  return "idle" as const
}
