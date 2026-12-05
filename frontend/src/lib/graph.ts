import type { Investigation, InvestigationNode, Listing, SwarmEvent } from "./api"
import { capabilityIO } from "./catalog"

export interface FlowNodeData extends Record<string, unknown> {
  kind: "root" | "capability" | "insight"
  capability: string
  state: InvestigationNode["state"] | null
  origin: InvestigationNode["origin"] | null
  chain: Listing[]
  final: Listing | null
  reason: string
  depth: number
  planSource: string
  confidence: number | null
  shown: boolean
  dim: boolean
}

export interface GraphNode {
  id: string
  position: { x: number; y: number }
  data: FlowNodeData
  type: "swarmNode"
}

export interface GraphEdge {
  id: string
  source: string
  target: string
  runtime: boolean
  toGap: boolean
}

const COL_W = 190
const ROW_H = 152
const ROOT = "__root"
const END = "__insight"

const ioOf = (capability: string, plan: Map<string, { consumes: string[]; produces: string[] }>) =>
  plan.get(capability) ?? capabilityIO(capability)

/**
 * The swarm as a dataflow graph: Orchestrator -> capability nodes -> Insight.
 *
 * Edges come from type overlap (A.produces n B.consumes), plus the parent edge a
 * runtime recruitment carries in need_detected.parent_task_id (or insight.swarm's
 * delegated_by). The post-stage (challenge) collects every otherwise-dangling node.
 */
export function buildGraph(
  investigation: Investigation,
  events: SwarmEvent[],
): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const planIO = new Map<string, { consumes: string[]; produces: string[] }>()
  const planNodes = (investigation.plan?.nodes ?? []) as Array<Record<string, any>>
  for (const n of planNodes) {
    if (typeof n?.capability === "string") {
      planIO.set(n.capability, {
        consumes: Array.isArray(n.consumes) ? n.consumes : [],
        produces: Array.isArray(n.produces) ? n.produces : [],
      })
    }
  }

  const nodes = investigation.nodes ?? []
  const ids = new Set(nodes.map((n) => n.capability))
  const isPost = (n: InvestigationNode) => n.origin === "post_stage"
  const post = nodes.filter(isPost)
  const work = nodes.filter((n) => !isPost(n))

  const runtimeParent = new Map<string, string>()
  for (const e of events) {
    if (e.type !== "need_detected") continue
    const capability = e.payload.capability as string
    const parentTask = e.payload.parent_task_id as string | undefined
    if (!capability) continue
    const parent = parentTask?.includes(":") ? parentTask.slice(parentTask.indexOf(":") + 1) : undefined
    if (parent && ids.has(parent)) runtimeParent.set(capability, parent)
  }

  const swarm = (investigation.insight?.swarm ?? []) as Array<Record<string, any>>
  const capabilityOfAgent = new Map<string, string>()
  for (const n of nodes) if (n.final) capabilityOfAgent.set(n.final[0], n.capability)
  for (const entry of swarm) {
    const capability = entry?.capability
    const by = entry?.delegated_by
    if (!capability || !by || runtimeParent.has(capability)) continue
    const parent = capabilityOfAgent.get(by)
    if (parent && parent !== capability) runtimeParent.set(capability, parent)
  }

  const edges: GraphEdge[] = []
  const seen = new Set<string>()
  const add = (source: string, target: string, runtime = false) => {
    const key = `${source}->${target}`
    if (source === target || seen.has(key)) return
    seen.add(key)
    const targetNode = nodes.find((n) => n.capability === target)
    edges.push({ id: key, source, target, runtime, toGap: targetNode?.state === "GAP" })
  }

  for (const a of work) {
    const produces = new Set(ioOf(a.capability, planIO).produces)
    if (!produces.size) continue
    for (const b of work) {
      if (a === b) continue
      if (ioOf(b.capability, planIO).consumes.some((t) => produces.has(t))) {
        add(a.capability, b.capability)
      }
    }
  }

  for (const [capability, parent] of runtimeParent) {
    if (ids.has(capability)) add(parent, capability, true)
  }

  const incoming = new Set(edges.map((e) => e.target))
  for (const n of work) if (!incoming.has(n.capability)) add(ROOT, n.capability)

  const outgoing = new Set(edges.filter((e) => e.source !== ROOT).map((e) => e.source))
  const sinks = work.filter((n) => !outgoing.has(n.capability))
  if (post.length) {
    for (const p of post) {
      for (const s of sinks) add(s.capability, p.capability)
      if (!edges.some((e) => e.target === p.capability)) add(ROOT, p.capability)
      add(p.capability, END)
    }
  } else {
    for (const s of sinks) add(s.capability, END)
  }
  if (!edges.some((e) => e.target === END)) add(ROOT, END)

  const depth = layerise([ROOT, ...nodes.map((n) => n.capability), END], edges)

  const byDepth = new Map<number, string[]>()
  for (const [id, d] of depth) {
    if (!byDepth.has(d)) byDepth.set(d, [])
    byDepth.get(d)!.push(id)
  }

  const y = new Map<string, number>()
  const maxDepth = Math.max(...depth.values())
  for (const d of [...byDepth.keys()].sort((a, b) => a - b)) {
    const layer = byDepth.get(d)!
    const parentY = (id: string) => {
      const parents = edges.filter((e) => e.target === id).map((e) => y.get(e.source))
      const known = parents.filter((v): v is number => typeof v === "number")
      return known.length ? known.reduce((a, b) => a + b, 0) / known.length : 0
    }
    layer.sort((a, b) => parentY(a) - parentY(b) || a.localeCompare(b))
    const span = (layer.length - 1) * ROW_H
    layer.forEach((id, i) => y.set(id, i * ROW_H - span / 2))
  }
  y.set(ROOT, 0)
  y.set(END, 0)

  const nodeOf = (capability: string): InvestigationNode | undefined =>
    nodes.find((n) => n.capability === capability)

  const out: GraphNode[] = []
  for (const [id, d] of depth) {
    const n = nodeOf(id)
    out.push({
      id,
      type: "swarmNode",
      position: { x: d * COL_W, y: y.get(id) ?? 0 },
      data: {
        kind: id === ROOT ? "root" : id === END ? "insight" : "capability",
        capability: id,
        state: n?.state ?? null,
        origin: n?.origin ?? null,
        chain: n?.chain ?? [],
        final: n?.final ?? null,
        reason: n?.reason ?? "",
        depth: d,
        shown: true,
        dim: false,
        planSource: String(investigation.plan?.source ?? "fallback"),
        confidence:
          typeof investigation.insight?.confidence === "number"
            ? (investigation.insight.confidence as number)
            : null,
      },
    })
  }
  out.sort((a, b) => a.position.x - b.position.x || a.position.y - b.position.y)
  void maxDepth
  return { nodes: out, edges }
}

/** depth = longest path from the root, so an edge always points rightwards. */
function layerise(ids: string[], edges: GraphEdge[]): Map<string, number> {
  const depth = new Map<string, number>(ids.map((id) => [id, 0]))
  const incoming = new Map<string, string[]>()
  for (const id of ids) incoming.set(id, [])
  for (const e of edges) incoming.get(e.target)?.push(e.source)

  for (let pass = 0; pass < ids.length; pass++) {
    let changed = false
    for (const id of ids) {
      const parents = incoming.get(id) ?? []
      if (!parents.length) continue
      const want = Math.max(...parents.map((p) => (depth.get(p) ?? 0) + 1))
      if (want > (depth.get(id) ?? 0)) {
        depth.set(id, want)
        changed = true
      }
    }
    if (!changed) break
  }

  const end = depth.get(END)
  if (typeof end === "number") {
    const deepest = Math.max(...[...depth.entries()].filter(([k]) => k !== END).map(([, v]) => v))
    depth.set(END, Math.max(end, deepest + 1))
  }
  return depth
}

export const GRAPH_ROOT = ROOT
export const GRAPH_END = END
