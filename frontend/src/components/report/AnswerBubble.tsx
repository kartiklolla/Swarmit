import { useState } from "react"
import { motion } from "motion/react"
import { ChevronDownIcon } from "lucide-react"
import { Mascot } from "@/components/Mascot"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { agentName, capabilityType } from "@/lib/catalog"
import { cn } from "@/lib/utils"
import { Redacted } from "./Redacted"

interface Insight {
  findings?: any[]
  hypotheses?: any[]
  contradictions?: any[]
  unsupported?: any[]
  gaps?: any[]
  open_questions?: string[]
  confidence?: number
  confidence_formula?: string
  narrative?: string | null
  narrative_label?: string
}

function Ring({ value }: { value: number }) {
  const r = 13
  const c = 2 * Math.PI * r
  return (
    <svg width="32" height="32" viewBox="0 0 32 32" className="-rotate-90 shrink-0">
      <circle cx="16" cy="16" r={r} fill="none" strokeWidth="3" className="stroke-muted" />
      <circle
        cx="16"
        cy="16"
        r={r}
        fill="none"
        strokeWidth="3"
        strokeLinecap="round"
        className="stroke-brand"
        strokeDasharray={c}
        strokeDashoffset={c * (1 - Math.max(0, Math.min(1, value)))}
      />
    </svg>
  )
}

function Pill({ n, label, tone }: { n: number; label: string; tone?: "fail" | "wait" }) {
  if (!n) return null
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[0.6875rem] font-medium",
        tone === "fail" && "bg-[var(--state-fail)]/15 text-[var(--state-fail)]",
        tone === "wait" && "bg-[var(--state-wait)]/15 text-[var(--state-wait)]",
        !tone && "bg-muted text-muted-foreground",
      )}
    >
      <span className="num">{n}</span>
      {label}
    </span>
  )
}

function Section({
  title,
  count,
  defaultOpen,
  children,
}: {
  title: string
  count: number
  defaultOpen?: boolean
  children: React.ReactNode
}) {
  const [open, setOpen] = useState(Boolean(defaultOpen))
  if (!count) return null
  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className="flex w-full items-center gap-2 border-t border-border/70 py-2.5 text-left">
        <ChevronDownIcon
          className={cn("size-3 shrink-0 text-muted-foreground transition-transform", !open && "-rotate-90")}
        />
        <span className="flex-1 text-[0.8125rem] font-medium">{title}</span>
        <span className="num text-[0.75rem] text-muted-foreground">{count}</span>
      </CollapsibleTrigger>
      <CollapsibleContent>
        <div className="flex flex-col gap-3 pb-3 pl-5">{children}</div>
      </CollapsibleContent>
    </Collapsible>
  )
}

function Verdict({ verdict }: { verdict: string }) {
  const refuted = verdict === "refuted" || verdict === "unsupported"
  return (
    <span
      className={cn(
        "shrink-0 rounded px-1.5 py-px text-[0.625rem] font-medium",
        refuted
          ? "bg-[var(--state-fail)]/15 text-[var(--state-fail)]"
          : "bg-[var(--state-done)]/15 text-[var(--state-done)]",
      )}
    >
      {verdict}
    </span>
  )
}

function Citations({ citations }: { citations: any[] }) {
  if (!citations?.length) {
    return (
      <span className="text-[0.6875rem] text-[var(--state-fail)]">no citation</span>
    )
  }
  return (
    <div className="flex flex-wrap gap-1">
      {citations.map((c, i) => (
        <Tooltip key={`${c?.evidence_id}-${i}`}>
          <TooltipTrigger
            render={
              <span className="num cursor-help rounded bg-muted px-1.5 py-0.5 text-[0.625rem] text-muted-foreground">
                {c?.evidence_id ?? "—"}
              </span>
            }
          />
          <TooltipContent className="max-w-sm text-pretty">
            <Redacted text={c?.quote ?? ""} />
          </TooltipContent>
        </Tooltip>
      ))}
    </div>
  )
}

export function AnswerBubble({
  insight,
  celebrate,
  children,
}: {
  insight: Insight
  celebrate: boolean
  children?: React.ReactNode
}) {
  const findings = insight.findings ?? []
  const contradictions = insight.contradictions ?? []
  const gaps = insight.gaps ?? []
  const questions = insight.open_questions ?? []
  const hypotheses = insight.hypotheses ?? []
  const unsupported = insight.unsupported ?? []
  const confidence = typeof insight.confidence === "number" ? insight.confidence : 0

  const byAgent = new Map<string, any[]>()
  for (const f of findings) {
    const key = f?.agent_id ?? "unknown"
    if (!byAgent.has(key)) byAgent.set(key, [])
    byAgent.get(key)!.push(f)
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, delay: 0.1, ease: [0.22, 1, 0.36, 1] }}
      className="flex w-full max-w-[82%] items-start gap-3 self-end"
    >
      <div className="min-w-0 flex-1 rounded-xl rounded-tr-[4px] border border-brand/20 bg-brand/10 px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="text-[0.8125rem] font-semibold text-brand">Orchestrator</span>
          <span className="rounded bg-[var(--state-wait)]/15 px-1.5 py-px text-[0.625rem] font-medium text-[var(--state-wait)]">
            {insight.narrative_label ?? "unvalidated"}
          </span>
        </div>

        {insight.narrative ? (
          <Redacted
            text={insight.narrative}
            className="mt-2 block text-[0.9375rem] leading-relaxed text-foreground/90"
          />
        ) : (
          <div className="mt-2 flex flex-col gap-1.5">
            <p className="text-[0.9375rem] leading-relaxed text-foreground/90">
              No LLM summary for this run.
            </p>
            <ul className="flex list-disc flex-col gap-1 pl-4">
              {findings.slice(0, 3).map((f, i) => (
                <li key={i} className="text-[0.8125rem] leading-relaxed text-muted-foreground">
                  <Redacted text={f?.statement ?? ""} />
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-2.5 border-t border-brand/15 pt-3">
          <Tooltip>
            <TooltipTrigger
              render={
                <span className="flex cursor-help items-center gap-2">
                  <Ring value={confidence} />
                  <span className="text-[0.8125rem]">
                    Confidence <span className="num font-medium">{confidence}</span>
                  </span>
                </span>
              }
            />
            <TooltipContent className="max-w-sm">
              {insight.confidence_formula ?? "no formula"}
            </TooltipContent>
          </Tooltip>
          <span className="ml-auto flex flex-wrap items-center gap-1.5">
            <Pill n={findings.length} label="findings" />
            <Pill n={contradictions.length} label="contradictions" tone="fail" />
            <Pill n={gaps.length} label="gaps" tone="wait" />
            <Pill n={questions.length} label="open questions" />
          </span>
        </div>

        <div className="mt-1">
          <Section title="Findings" count={findings.length}>
            {[...byAgent.entries()].map(([agent, items]) => {
              const Icon = capabilityType(items[0]?.capability ?? "").icon
              return (
                <div key={agent} className="flex flex-col gap-2">
                  <span className="flex items-center gap-1.5 text-[0.75rem] font-medium text-muted-foreground">
                    <Icon className="size-3" />
                    {agentName(agent)}
                  </span>
                  {items.map((f, i) => (
                    <div key={i} className="flex flex-col gap-1 border-l border-border pl-2.5">
                      <div className="flex items-start gap-2">
                        <Redacted
                          text={f?.statement ?? ""}
                          className="flex-1 text-[0.8125rem] leading-relaxed"
                        />
                        <Verdict verdict={f?.verdict ?? "unchallenged"} />
                      </div>
                      <Citations citations={f?.citations ?? []} />
                    </div>
                  ))}
                </div>
              )
            })}
          </Section>

          <Section title="Hypotheses" count={hypotheses.length}>
            {hypotheses.map((h, i) => (
              <p key={i} className="text-[0.8125rem] leading-relaxed text-muted-foreground">
                <Redacted text={h?.statement ?? h?.text ?? JSON.stringify(h)} />
              </p>
            ))}
          </Section>

          <Section title="Contradictions" count={contradictions.length} defaultOpen>
            {contradictions.map((k, i) => (
              <div key={i} className="flex flex-col gap-1">
                <span className="num text-[0.75rem] text-foreground/80">
                  {k?.subject} / {k?.predicate}
                </span>
                <div className="flex flex-col gap-0.5">
                  {(k?.sides ?? []).map((s: any, j: number) => (
                    <span key={j} className="text-[0.8125rem] text-muted-foreground">
                      {agentName(s?.agent_id ?? "")}{" "}
                      <span className="num text-foreground/70">
                        ({s?.polarity} {s?.value})
                      </span>
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </Section>

          <Section title="Gaps" count={gaps.length} defaultOpen>
            {gaps.map((g, i) => (
              <div key={i} className="flex flex-wrap items-baseline gap-1.5">
                <span className="rounded bg-[var(--state-wait)]/15 px-1.5 py-px text-[0.625rem] font-medium text-[var(--state-wait)]">
                  {g?.kind}
                </span>
                <span className="num text-[0.75rem] text-foreground/80">
                  {g?.capability ?? g?.type}
                </span>
                <span className="w-full text-[0.8125rem] leading-relaxed text-muted-foreground">
                  <Redacted text={g?.reason ?? ""} />
                </span>
              </div>
            ))}
          </Section>

          <Section title="Open questions" count={questions.length}>
            <ol className="flex list-decimal flex-col gap-1.5 pl-4">
              {questions.map((q, i) => (
                <li key={i} className="text-[0.8125rem] leading-relaxed text-muted-foreground">
                  <Redacted text={q} />
                </li>
              ))}
            </ol>
          </Section>

          <Section title="Unsupported claims" count={unsupported.length}>
            {unsupported.map((u, i) => (
              <div key={i} className="flex flex-col gap-0.5">
                <Redacted
                  text={u?.statement ?? u?.claim_id ?? ""}
                  className="text-[0.8125rem] leading-relaxed text-muted-foreground"
                />
                <span className="text-[0.6875rem] text-muted-foreground/70">{u?.why}</span>
              </div>
            ))}
          </Section>
        </div>

        {children}
      </div>

      <motion.span
        className="mt-0.5 grid size-9 shrink-0 place-items-center rounded-full bg-brand/12 ring-1 ring-brand/25"
        animate={celebrate ? { y: [0, -9, 0] } : { y: 0 }}
        transition={celebrate ? { duration: 0.5, ease: "easeOut" } : undefined}
      >
        <Mascot size={22} />
      </motion.span>
    </motion.div>
  )
}
