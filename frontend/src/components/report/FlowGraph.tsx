import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  Handle, Position, ReactFlow, type Edge, type Node, type NodeProps, type ReactFlowInstance,
} from "@xyflow/react"
import { CheckIcon, SparklesIcon } from "lucide-react"
import { Mascot } from "@/components/Mascot"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { Investigation, SwarmEvent } from "@/lib/api"
import { agentName, capabilityLabel, capabilityType } from "@/lib/catalog"
import { GRAPH_END, GRAPH_ROOT, buildGraph, type FlowNodeData } from "@/lib/graph"
import { cn } from "@/lib/utils"
import "@xyflow/react/dist/style.css"

const DOT = "!size-1.5 !min-w-0 !min-h-0 !rounded-full !border-0 !bg-[#55555f]"

function Pips({ level }: { level: string }) {
  return (
    <span className="num absolute top-1.5 right-1.5 inline-flex items-center gap-0.5 rounded bg-black/35 px-1 py-px text-[0.5rem] leading-none text-white/70">
      {level}
      {level === "L3" && <SparklesIcon className="size-1.5" />}
    </span>
  )
}

function SwarmNode({ data, id }: NodeProps<Node<FlowNodeData>>) {
  const { kind, capability, state, origin, chain, final, reason, planSource, confidence, shown, dim } = data
  const root = kind === "root"
  const end = kind === "insight"
  const gap = state === "GAP"
  const failed = state === "FAILED"
  const done = state === "DONE"
  const Icon = capabilityType(capability).icon

  const swapped = chain.length > 1 && final && chain[0][0] !== final[0]
  const upgraded = chain.length > 1 && final && chain[0][0] === final[0] && chain[0][1] !== final[1]

  const title = root
    ? "Orchestrator"
    : end
      ? "Insight"
      : gap
        ? "gap · no eligible agent"
        : final
          ? agentName(final[0])
          : capabilityLabel(capability)

  const sub = root
    ? `plan: ${planSource}`
    : end
      ? confidence !== null
        ? `confidence ${confidence}`
        : "report"
      : `${capabilityLabel(capability)}${final ? ` · ${final[1]}` : ""}`

  const tooltip = gap
    ? reason || "No eligible agent"
    : chain.length > 1
      ? chain.map(([a, l]) => `${agentName(a)} ${l}`).join(" → ")
      : null

  const tile = (
    <div
      className={cn(
        "relative grid size-[68px] place-items-center border transition-colors",
        root ? "rounded-l-full rounded-r-2xl" : "rounded-2xl",
        gap
          ? "border-dashed border-[var(--state-wait)]/60 bg-transparent"
          : "border-transparent bg-panel",
        done && "ring-1 ring-[var(--state-done)]/45",
        failed && "ring-1 ring-[var(--state-fail)]/60",
        !gap && !done && !failed && !root && !end && "ring-1 ring-border",
        end && "ring-1 ring-brand/40",
      )}
    >
      {root ? (
        <Mascot size={30} />
      ) : end ? (
        <SparklesIcon className="size-[26px] text-brand" strokeWidth={1.6} />
      ) : (
        <Icon
          className={cn("size-[26px]", gap ? "text-muted-foreground/60" : "text-white")}
          strokeWidth={1.6}
        />
      )}
      {!root && !end && !gap && final && <Pips level={final[1]} />}
      {done && (
        <span className="absolute -right-1 -bottom-1 grid size-3.5 place-items-center rounded-full bg-[var(--state-done)]">
          <CheckIcon className="size-2.5 text-black" strokeWidth={3} />
        </span>
      )}
    </div>
  )

  return (
    <div
      className="flex w-[150px] flex-col items-center"
      data-node-id={id}
      style={{
        opacity: shown ? (dim ? 0.35 : 1) : 0,
        scale: shown ? 1 : 0.92,
        transition: "opacity 320ms ease, scale 320ms cubic-bezier(.22,1,.36,1)",
      }}
    >
      {origin === "runtime" && (
        <span className="mb-1 rounded-full bg-brand/18 px-1.5 py-px text-[0.5625rem] font-medium text-brand">
          runtime
        </span>
      )}
      {tooltip ? (
        <Tooltip>
          <TooltipTrigger render={tile} />
          <TooltipContent className="max-w-xs">{tooltip}</TooltipContent>
        </Tooltip>
      ) : (
        tile
      )}
      <div className="mt-2 flex flex-col items-center gap-px text-center">
        <span className="text-[0.78125rem] leading-tight font-medium text-foreground">{title}</span>
        <span className="num text-[0.6875rem] leading-tight text-muted-foreground">{sub}</span>
        {swapped && final && (
          <span className="text-[0.6875rem] leading-tight text-[var(--state-fail)]">
            {agentName(chain[0][0])} ✕
          </span>
        )}
        {upgraded && final && (
          <span className="num text-[0.6875rem] leading-tight text-muted-foreground/80">
            {chain[0][1]} → {final[1]}
          </span>
        )}
      </div>
      <Handle type="target" position={Position.Left} className={DOT} isConnectable={false} />
      <Handle type="source" position={Position.Right} className={DOT} isConnectable={false} />
    </div>
  )
}

const nodeTypes = { swarmNode: SwarmNode }

const reduceMotion = () =>
  typeof window !== "undefined" &&
  window.matchMedia?.("(prefers-reduced-motion: reduce)").matches

export function FlowGraph({
  investigation,
  events,
}: {
  investigation: Investigation
  events: SwarmEvent[]
}) {
  const { nodes: built, edges: builtEdges } = useMemo(
    () => buildGraph(investigation, events),
    [investigation, events],
  )
  const [hovered, setHovered] = useState<string | null>(null)
  const [revealed, setRevealed] = useState(() => (reduceMotion() ? Infinity : -1))
  const revealedRef = useRef(revealed)
  revealedRef.current = revealed

  const maxDepth = useMemo(() => Math.max(0, ...built.map((n) => n.data.depth)), [built])

  /** A one-row swarm should not sit in a 560px box. */
  const height = useMemo(() => {
    const perLayer = new Map<number, number>()
    for (const n of built) perLayer.set(n.data.depth, (perLayer.get(n.data.depth) ?? 0) + 1)
    const rows = Math.max(1, ...perLayer.values())
    return Math.min(560, Math.max(280, rows * 152 + 110))
  }, [built])

  useEffect(() => {
    const t = window.setTimeout(() => flow.current?.fitView({ padding: 0.15 }), 60)
    return () => window.clearTimeout(t)
  }, [built.length])

  // Monotonic: a live report keeps streaming, and a graph that grows must not
  // restart the reveal and blank out the nodes already on screen.
  useEffect(() => {
    if (revealedRef.current === Infinity || !maxDepth) return
    if (revealedRef.current >= maxDepth) return
    let d = revealedRef.current
    const id = window.setInterval(() => {
      d += 1
      setRevealed(d)
      if (d >= maxDepth) window.clearInterval(id)
    }, 90)
    return () => window.clearInterval(id)
  }, [maxDepth])

  const wrapRef = useRef<HTMLDivElement>(null)
  const flow = useRef<ReactFlowInstance<Node<FlowNodeData>, Edge> | null>(null)

  // The page is still laying out when React Flow first measures, so fitView can land
  // on a stale size and park the graph off-screen until a reload. Re-fit on resize.
  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    let raf = 0
    const refit = () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => flow.current?.fitView({ padding: 0.15 }))
    }
    const ro = new ResizeObserver(refit)
    ro.observe(el)
    return () => {
      ro.disconnect()
      cancelAnimationFrame(raf)
    }
  }, [])

  const connected = useCallback(
    (edgeSource: string, edgeTarget: string) =>
      hovered !== null && (edgeSource === hovered || edgeTarget === hovered),
    [hovered],
  )

  const nodes: Node<FlowNodeData>[] = useMemo(
    () =>
      built.map((n) => {
        const shown = revealed >= n.data.depth
        const dim = hovered !== null && hovered !== n.id &&
          !builtEdges.some(
            (e) =>
              (e.source === hovered && e.target === n.id) ||
              (e.target === hovered && e.source === n.id),
          )
        return {
          id: n.id,
          type: "swarmNode" as const,
          position: n.position,
          data: { ...n.data, shown, dim },
          draggable: false,
          connectable: false,
        }
      }),
    [built, builtEdges, hovered, revealed],
  )

  const edges: Edge[] = useMemo(
    () =>
      builtEdges.map((e) => {
        const sourceDepth = built.find((n) => n.id === e.source)?.data.depth ?? 0
        const shown = revealed > sourceDepth
        const active = connected(e.source, e.target)
        const dim = hovered !== null && !active
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          type: "default",
          animated: false,
          style: {
            stroke: active ? "var(--brand)" : e.runtime ? "var(--brand)" : "#4a4a52",
            strokeWidth: 1.5,
            strokeDasharray: e.toGap ? "4 4" : undefined,
            opacity: shown ? (dim ? 0.25 : e.runtime ? 0.85 : 1) : 0,
            transition: "opacity 300ms ease, stroke 200ms ease",
          },
        }
      }),
    [builtEdges, built, connected, hovered, revealed],
  )

  const summary = useMemo(() => {
    const ns = investigation.nodes ?? []
    const runtime = ns.filter((n) => n.origin === "runtime").length
    const gaps = ns.filter((n) => n.state === "GAP").length
    const parts = [`${ns.length} agents`]
    if (runtime) parts.push(`${runtime} recruited at runtime`)
    if (gaps) parts.push(`${gaps} gap${gaps > 1 ? "s" : ""}`)
    return parts.join(" · ")
  }, [investigation.nodes])

  return (
    <section className="flex flex-col gap-3">
      <div className="flex items-baseline gap-3">
        <h2 className="text-[0.9375rem] font-semibold tracking-tight">How the swarm worked</h2>
        <span className="num text-[0.75rem] text-muted-foreground">{summary}</span>
      </div>
      <div
        ref={wrapRef}
        style={{ height }}
        className="w-full overflow-hidden rounded-2xl border border-border bg-background transition-[height] duration-300"
      >
        <ReactFlow
          onInit={(inst) => {
            flow.current = inst
            inst.fitView({ padding: 0.15 })
          }}
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          fitView
          fitViewOptions={{ padding: 0.15 }}
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable={false}
          panOnDrag
          zoomOnScroll={false}
          zoomOnPinch
          preventScrolling={false}
          proOptions={{ hideAttribution: true }}
          onNodeMouseEnter={(_, n) => setHovered(n.id)}
          onNodeMouseLeave={() => setHovered(null)}
        />
      </div>
    </section>
  )
}

export { GRAPH_END, GRAPH_ROOT }
