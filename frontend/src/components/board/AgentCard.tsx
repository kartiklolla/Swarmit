import { useEffect, useRef, useState } from "react"
import { motion } from "motion/react"
import { CheckIcon, SparklesIcon } from "lucide-react"
import { agentName, agentVendor, capabilityType } from "@/lib/catalog"
import { cardVisualState, type BoardCard } from "@/lib/board"
import { cn } from "@/lib/utils"

const LEVELS = ["L1", "L2", "L3"]

function LevelPips({ levels, current }: { levels: string[]; current: string | null }) {
  return (
    <div className="flex items-center gap-1">
      {LEVELS.filter((l) => levels.includes(l)).map((level) => {
        const lit = level === current
        return (
          <span
            key={level}
            className={cn(
              "num inline-flex items-center gap-0.5 rounded px-1 py-px text-[0.5625rem] leading-none transition-colors",
              lit
                ? "bg-brand/18 text-brand ring-1 ring-brand/35"
                : "bg-muted text-muted-foreground/55",
            )}
            title={level === "L3" ? "L3 runs through the external LLM" : undefined}
          >
            {level}
            {level === "L3" && <SparklesIcon className="size-2" />}
          </span>
        )
      })}
    </div>
  )
}

function Beam() {
  return (
    <>
      <span className="pointer-events-none absolute inset-0 overflow-hidden rounded-[inherit]">
        <span className="absolute top-1/2 left-1/2 aspect-square w-[150%] -translate-x-1/2 -translate-y-1/2 animate-spin bg-[conic-gradient(from_0deg,transparent_0deg,transparent_250deg,var(--state-run)_320deg,#a9c4ff_350deg,transparent_360deg)] [animation-duration:2.4s]" />
      </span>
      <span className="pointer-events-none absolute inset-px rounded-[calc(var(--radius)-1px)] bg-card" />
    </>
  )
}

interface AgentCardProps {
  card: BoardCard
  lifted: boolean
  onSelect: (capability: string | null) => void
  children?: React.ReactNode
}

export function AgentCard({ card, lifted, onSelect, children }: AgentCardProps) {
  const visual = cardVisualState(card)
  const type = capabilityType(card.capability ?? "")
  const Icon = type.icon
  const [shake, setShake] = useState(false)
  const was = useRef(visual)

  useEffect(() => {
    const bad = visual === "failed" || visual === "quarantined"
    if (bad && was.current !== visual) {
      setShake(true)
      const t = window.setTimeout(() => setShake(false), 460)
      was.current = visual
      return () => window.clearTimeout(t)
    }
    was.current = visual
  }, [visual])

  if (card.kind === "gap") {
    return (
      <motion.div
        layout
        layoutId={card.id}
        initial={{ opacity: 0, scale: 0.96 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ type: "spring", stiffness: 420, damping: 36 }}
        className="rounded-xl border border-dashed border-muted-foreground/35 bg-transparent p-3"
      >
        <div className="flex items-center gap-2">
          <Icon className="size-3.5 shrink-0 text-muted-foreground/60" />
          <span className="truncate text-[0.8125rem] font-medium text-muted-foreground">
            {type.label}
          </span>
        </div>
        <p className="mt-2 text-[0.6875rem] leading-relaxed break-words text-muted-foreground/75">
          No eligible agent: <span className="num [overflow-wrap:anywhere]">{card.capability}</span> · escalated
        </p>
        {card.gapReason && (
          <p className="mt-1.5 text-[0.6875rem] leading-relaxed text-muted-foreground/55">
            {card.gapReason}
          </p>
        )}
      </motion.div>
    )
  }

  const dimmed = Boolean(card.rejectedReason) && card.column === "bazaar"

  return (
    <motion.div
      layout
      layoutId={card.id}
      transition={{
        layout: { duration: 0.95, ease: [0.32, 0.72, 0.28, 1] },
        scale: { duration: 0.3, ease: "easeOut" },
      }}
      animate={lifted ? { scale: 1.03, zIndex: 30 } : { scale: 1, zIndex: 1 }}
      className={cn("relative rounded-xl", lifted && "shadow-[0_18px_34px_-14px_rgba(0,0,0,.7)]")}
    >
      <button
        type="button"
        onClick={() => onSelect(card.capability)}
        className={cn(
          "relative block w-full overflow-hidden rounded-xl bg-card p-3 text-left ring-1 transition-colors",
          "hover:bg-accent/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand",
          visual === "idle" && "ring-border",
          visual === "picked" && "ring-muted-foreground/35",
          visual === "running" && "ring-transparent",
          visual === "waiting" && "ring-[var(--state-wait)]/55 [animation:wait-pulse_2s_ease-in-out_infinite]",
          visual === "done" && "ring-[var(--state-done)]/55",
          (visual === "failed" || visual === "quarantined") && "ring-[var(--state-fail)]/65",
          dimmed && "opacity-45 hover:opacity-80",
          shake && "shake-once",
        )}
      >
        {visual === "running" && <Beam />}
        <div className="relative flex flex-col gap-2">
          <div className="flex items-start gap-2">
            <div className="flex min-w-0 flex-1 flex-col gap-1.5">
              <div className="flex items-center gap-1.5">
                <span className="truncate text-[0.8125rem] leading-tight font-semibold tracking-tight">
                  {agentName(card.agentId)}
                </span>
                {visual === "done" && (
                  <CheckIcon className="size-3 shrink-0 text-[var(--state-done)]" />
                )}
              </div>
              <span className="inline-flex w-fit max-w-full items-center gap-1 rounded-md bg-muted px-1.5 py-0.5 text-[0.625rem] font-medium text-muted-foreground">
                <Icon className="size-2.5 shrink-0" />
                <span className="truncate">{type.label}</span>
              </span>
            </div>
            {card.score !== null && (
              <div className="flex shrink-0 flex-col items-end gap-1.5 pt-px">
                <span className="num text-[0.8125rem] leading-none font-medium">{card.score}</span>
                <span className="h-[2px] w-5 overflow-hidden rounded-full bg-muted-foreground/20">
                  <span
                    className={cn(
                      "block h-full rounded-full transition-all duration-500",
                      card.trust < 0.5 ? "bg-[var(--state-fail)]" : "bg-brand/70",
                    )}
                    style={{ width: `${Math.max(4, Math.round(card.trust * 100))}%` }}
                  />
                </span>
              </div>
            )}
          </div>

          <div className="flex items-center justify-between gap-2">
            <span className="truncate text-[0.625rem] text-muted-foreground/70">
              {agentVendor(card.agentId)}
            </span>
            <LevelPips levels={card.levels} current={card.level} />
          </div>

          {(card.quarantined || card.swappedOut || card.origin === "runtime" || dimmed) && (
            <div className="flex flex-wrap items-center gap-1 border-t border-border/70 pt-2">
              {card.quarantined && (
                <span className="rounded bg-[var(--state-fail)]/15 px-1.5 py-0.5 text-[0.625rem] font-medium text-[var(--state-fail)]">
                  Quarantined
                </span>
              )}
              {card.origin === "runtime" && (
                <span className="rounded bg-brand/15 px-1.5 py-0.5 text-[0.625rem] font-medium text-brand">
                  runtime
                </span>
              )}
              {card.swappedOut && !card.quarantined && (
                <span className="rounded bg-muted px-1.5 py-0.5 text-[0.625rem] font-medium text-muted-foreground">
                  swapped out
                </span>
              )}
              {dimmed && card.rejectedReason && (
                <span className="w-full truncate text-[0.625rem] text-muted-foreground/70" title={card.rejectedReason}>
                  {card.rejectedReason}
                </span>
              )}
            </div>
          )}
        </div>
      </button>
      {children}
    </motion.div>
  )
}
