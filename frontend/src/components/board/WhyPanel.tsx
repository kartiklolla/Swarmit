import { useEffect, useMemo, useRef, useState } from "react"
import { AnimatePresence, motion } from "motion/react"
import { ChevronDownIcon, PanelLeftCloseIcon, PanelLeftOpenIcon, SparklesIcon } from "lucide-react"
import type { Investigation, SwarmEvent } from "@/lib/api"
import { agentName, capabilityLabel } from "@/lib/catalog"
import { cn } from "@/lib/utils"

interface Pick {
  agentId: string
  level: string
  score: number | null
  label: string | null
}

interface Block {
  capability: string
  rule: string | null
  picks: Pick[]
  runnersUp: Array<{ agentId: string; level: string; score: number | null }>
  rejected: Array<{ agentId: string; level: string; reason: string }>
  recoveries: Array<{ trigger: string; action: string; reason: string }>
  scores: Array<{ agentId: string; before: number | null; after: number | null; why: string }>
  runtime: { reason: string; by: string } | null
}

function buildBlocks(events: SwarmEvent[]): Block[] {
  const blocks = new Map<string, Block>()
  const capabilityOfAgent = new Map<string, string>()

  const get = (capability: string) => {
    if (!blocks.has(capability)) {
      blocks.set(capability, {
        capability, rule: null, picks: [], runnersUp: [], rejected: [],
        recoveries: [], scores: [], runtime: null,
      })
    }
    return blocks.get(capability)!
  }

  for (const e of events) {
    const p = e.payload as Record<string, any>
    switch (e.type) {
      case "candidates_considered": {
        const b = get(p.capability)
        b.rule = p.rule ?? b.rule
        for (const c of (p.candidates ?? []) as any[]) {
          if (c?.rejected_because) continue
          if (!b.runnersUp.some((r) => r.agentId === c.agent_id && r.level === c.level)) {
            b.runnersUp.push({ agentId: c.agent_id, level: c.level, score: c.score ?? null })
          }
        }
        break
      }
      case "candidate_rejected": {
        const b = get(p.capability)
        if (!b.rejected.some((r) => r.agentId === p.agent_id && r.level === p.level)) {
          b.rejected.push({ agentId: p.agent_id, level: p.level, reason: p.reason })
        }
        break
      }
      case "agent_selected": {
        const b = get(p.capability)
        b.rule = p.rule ?? b.rule
        capabilityOfAgent.set(p.agent_id, p.capability)
        b.picks.push({
          agentId: p.agent_id, level: p.level,
          score: typeof p.score === "number" ? p.score : null,
          label: p.competence_label ?? null,
        })
        break
      }
      case "need_detected": {
        const b = get(p.capability)
        b.runtime = { reason: p.reason ?? "", by: p.delegated_by ?? "" }
        break
      }
      case "capability_gap": {
        const b = get(p.capability)
        if (!b.rejected.length && p.reason) {
          b.rejected.push({ agentId: "—", level: "", reason: p.reason })
        }
        break
      }
      case "recovery_decided": {
        const b = get(p.capability)
        b.recoveries.push({ trigger: p.trigger ?? "", action: p.action ?? "", reason: p.reason ?? "" })
        break
      }
      case "score_changed": {
        const capability = p.capability ?? capabilityOfAgent.get(p.agent_id)
        if (!capability) break
        const b = get(capability)
        if (p.kind === "trust") {
          b.scores.push({
            agentId: p.agent_id,
            before: Math.round((p.trust_before ?? 0) * 100),
            after: Math.round((p.trust_after ?? 0) * 100),
            why: `trust · ${p.violation ?? ""}`,
          })
        } else {
          b.scores.push({
            agentId: p.agent_id,
            before: p.score_before ?? null,
            after: p.score_after ?? null,
            why: (p.reasons ?? []).join("; ") || "settled after review",
          })
        }
        break
      }
    }
  }
  return [...blocks.values()]
}

function SourceBadge({ source }: { source: string }) {
  const map: Record<string, { label: string; className: string }> = {
    llm: { label: "llm", className: "bg-brand/15 text-brand" },
    cache: { label: "cache", className: "bg-[var(--state-run)]/15 text-[var(--state-run)]" },
    fallback: { label: "rules-fallback", className: "bg-muted text-muted-foreground" },
  }
  const m = map[source] ?? map.fallback
  return (
    <span className={cn("num rounded px-1.5 py-0.5 text-[0.625rem] font-medium", m.className)}>
      {m.label}
    </span>
  )
}

function CapabilityBlock({
  block,
  focused,
  registerRef,
}: {
  block: Block
  focused: boolean
  registerRef: (el: HTMLDivElement | null) => void
}) {
  const [open, setOpen] = useState(true)
  const [showRejected, setShowRejected] = useState(false)
  const winner = block.picks.at(-1)
  const earlier = block.picks.slice(0, -1)

  useEffect(() => {
    if (focused) setOpen(true)
  }, [focused])

  return (
    <div
      ref={registerRef}
      className={cn(
        "rounded-xl px-3 py-2.5 ring-1 transition-colors duration-500",
        focused ? "bg-brand/8 ring-brand/45" : "bg-card/50 ring-border",
      )}
    >
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 text-left"
      >
        <ChevronDownIcon
          className={cn("size-3 shrink-0 text-muted-foreground transition-transform", !open && "-rotate-90")}
        />
        <span className="flex-1 truncate text-[0.75rem] font-semibold tracking-tight">
          {capabilityLabel(block.capability)}
        </span>
        {winner?.score !== null && winner?.score !== undefined && (
          <span className="num text-[0.75rem] text-muted-foreground">{winner.score}</span>
        )}
      </button>

      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
            className="overflow-hidden"
          >
            <div className="flex flex-col gap-2 pt-2.5 pl-5">
              {block.runtime && (
                <p className="rounded-lg bg-brand/10 px-2 py-1.5 text-[0.6875rem] leading-relaxed text-brand">
                  Recruited mid-run{block.runtime.by ? ` by ${agentName(block.runtime.by)}` : ""}
                  {block.runtime.reason ? `: ${block.runtime.reason}` : ""}
                </p>
              )}

              {winner ? (
                <div className="flex items-baseline gap-2">
                  <span className="size-1.5 shrink-0 translate-y-[-1px] rounded-full bg-[var(--state-done)]" />
                  <span className="flex-1 text-[0.75rem] font-medium">
                    {agentName(winner.agentId)}{" "}
                    <span className="num text-muted-foreground">{winner.level}</span>
                  </span>
                  <span className="num text-[0.75rem]">{winner.score ?? "—"}</span>
                </div>
              ) : (
                <p className="text-[0.6875rem] text-muted-foreground">No agent selected.</p>
              )}

              {winner?.label && (
                <span className="num w-fit rounded bg-muted px-1.5 py-0.5 text-[0.625rem] text-muted-foreground">
                  {winner.label}
                </span>
              )}

              {earlier.map((p, i) => (
                <div key={`${p.agentId}-${i}`} className="flex items-baseline gap-2 pl-3.5 opacity-60">
                  <span className="flex-1 text-[0.6875rem] line-through">
                    {agentName(p.agentId)} <span className="num">{p.level}</span>
                  </span>
                  <span className="num text-[0.6875rem]">{p.score ?? "—"}</span>
                </div>
              ))}

              {block.runnersUp
                .filter((r) => !(r.agentId === winner?.agentId && r.level === winner?.level))
                .map((r) => (
                  <div key={`${r.agentId}-${r.level}`} className="flex items-baseline gap-2 pl-3.5">
                    <span className="flex-1 truncate text-[0.6875rem] text-muted-foreground">
                      {agentName(r.agentId)} <span className="num">{r.level}</span>
                    </span>
                    <span className="num text-[0.6875rem] text-muted-foreground">{r.score ?? "—"}</span>
                  </div>
                ))}

              {block.recoveries.map((r, i) => (
                <p
                  key={i}
                  className="rounded-lg bg-[var(--state-wait)]/10 px-2 py-1.5 text-[0.6875rem] leading-relaxed text-[var(--state-wait)]"
                >
                  <span className="num">{r.trigger} → {r.action}</span>
                  {r.reason ? ` · ${r.reason}` : ""}
                </p>
              ))}

              {block.scores.map((s, i) => (
                <p key={i} className="text-[0.6875rem] leading-relaxed text-muted-foreground">
                  {agentName(s.agentId)}{" "}
                  <span className="num text-foreground">
                    {s.before ?? "—"} → {s.after ?? "—"}
                  </span>{" "}
                  · {s.why}
                </p>
              ))}

              {block.rejected.length > 0 && (
                <div className="flex flex-col gap-1.5">
                  <button
                    type="button"
                    onClick={() => setShowRejected((v) => !v)}
                    className="flex w-fit items-center gap-1 text-[0.6875rem] text-muted-foreground hover:text-foreground"
                  >
                    <ChevronDownIcon
                      className={cn("size-2.5 transition-transform", !showRejected && "-rotate-90")}
                    />
                    {block.rejected.length} rejected
                  </button>
                  {showRejected &&
                    block.rejected.map((r, i) => (
                      <p key={i} className="pl-3.5 text-[0.6875rem] leading-relaxed text-muted-foreground/80">
                        <span className="text-foreground/70">{agentName(r.agentId)}</span>
                        {r.level && <span className="num"> {r.level}</span>} · {r.reason}
                      </p>
                    ))}
                </div>
              )}

              {block.rule && (
                <p className="num border-t border-border/70 pt-2 text-[0.5625rem] leading-relaxed text-muted-foreground/60">
                  {block.rule}
                </p>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

interface WhyPanelProps {
  investigation: Investigation | null
  events: SwarmEvent[]
  focused: string | null
  collapsed: boolean
  onToggle: () => void
}

export function WhyPanel({ investigation, events, focused, collapsed, onToggle }: WhyPanelProps) {
  const blocks = useMemo(() => buildBlocks(events), [events])
  const refs = useRef(new Map<string, HTMLDivElement>())

  useEffect(() => {
    if (!focused) return
    refs.current.get(focused)?.scrollIntoView({ behavior: "smooth", block: "center" })
  }, [focused])

  const plan = investigation?.plan
  const rationale = typeof plan?.rationale === "string" ? plan.rationale.trim() : ""
  const source = typeof plan?.source === "string" ? plan.source : "fallback"
  const capabilities = Array.isArray(plan?.capabilities) ? (plan!.capabilities as string[]) : []
  const runtimeCaps = new Set(blocks.filter((b) => b.runtime).map((b) => b.capability))

  if (collapsed) {
    return (
      <aside className="flex w-11 shrink-0 flex-col items-center gap-3 border-r border-border bg-panel py-4">
        <button
          type="button"
          onClick={onToggle}
          aria-label="Show why these agents"
          className="grid size-7 place-items-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground"
        >
          <PanelLeftOpenIcon className="size-4" />
        </button>
        <span
          className="text-[0.6875rem] font-medium tracking-wide text-muted-foreground"
          style={{ writingMode: "vertical-rl" }}
        >
          Why these agents
        </span>
      </aside>
    )
  }

  return (
    <aside className="flex w-[19rem] shrink-0 flex-col border-r border-border bg-panel">
      <div className="flex items-center gap-2 border-b border-border px-4 py-3">
        <h2 className="flex-1 text-[0.8125rem] font-semibold tracking-tight">Why these agents</h2>
        <button
          type="button"
          onClick={onToggle}
          aria-label="Collapse the panel"
          className="grid size-7 place-items-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground"
        >
          <PanelLeftCloseIcon className="size-4" />
        </button>
      </div>

      <div className="thin-scrollbar flex flex-1 flex-col gap-3 overflow-y-auto p-3">
        {investigation && (
        <section className="flex flex-col gap-2.5 rounded-xl bg-card/60 p-3 ring-1 ring-border">
          <div className="flex items-center gap-2">
            <SparklesIcon className="size-3 text-muted-foreground" />
            <h3 className="flex-1 text-[0.75rem] font-semibold tracking-tight">Orchestrator's plan</h3>
            <SourceBadge source={rationale ? source : "fallback"} />
          </div>
          <p className="text-[0.6875rem] leading-relaxed text-muted-foreground">
            {rationale || "Planned by rules: no LLM configured"}
          </p>
          {capabilities.length > 0 && (
            <div className="flex flex-wrap gap-1 border-t border-border/70 pt-2.5">
              {capabilities.map((c) => (
                <span
                  key={c}
                  className={cn(
                    "rounded px-1.5 py-0.5 text-[0.625rem] font-medium",
                    runtimeCaps.has(c)
                      ? "bg-brand/18 text-brand ring-1 ring-brand/35"
                      : "bg-muted text-muted-foreground",
                  )}
                  title={runtimeCaps.has(c) ? "added at runtime" : undefined}
                >
                  {capabilityLabel(c)}
                </span>
              ))}
            </div>
          )}
        </section>
        )}

        {blocks.length === 0 && (
          <p className="px-1 py-3 text-[0.6875rem] leading-relaxed text-muted-foreground">
            {investigation
              ? "Selections appear here as the marketplace scores candidates."
              : "No investigation open. Start one to see why each agent was hired."}
          </p>
        )}

        {blocks.map((b) => (
          <CapabilityBlock
            key={b.capability}
            block={b}
            focused={focused === b.capability}
            registerRef={(el) => {
              if (el) refs.current.set(b.capability, el)
              else refs.current.delete(b.capability)
            }}
          />
        ))}
      </div>
    </aside>
  )
}
