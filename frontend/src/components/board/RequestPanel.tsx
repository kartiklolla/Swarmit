import { useEffect, useRef, useState } from "react"
import { TriangleAlertIcon } from "lucide-react"
import type { HumanRequest } from "@/lib/api"
import { agentName } from "@/lib/catalog"
import { cn } from "@/lib/utils"

function Countdown({ seconds, startedAt }: { seconds: number; startedAt: number }) {
  const [left, setLeft] = useState(seconds)
  useEffect(() => {
    const tick = () => setLeft(Math.max(0, seconds - (Date.now() - startedAt) / 1000))
    tick()
    const id = window.setInterval(tick, 250)
    return () => window.clearInterval(id)
  }, [seconds, startedAt])

  const r = 9
  const circumference = 2 * Math.PI * r
  const ratio = seconds > 0 ? left / seconds : 0
  return (
    <span className="inline-flex items-center gap-1.5" title={`${Math.ceil(left)}s until this is auto-denied`}>
      <svg width="22" height="22" viewBox="0 0 22 22" className="-rotate-90">
        <circle cx="11" cy="11" r={r} fill="none" strokeWidth="2" className="stroke-muted" />
        <circle
          cx="11"
          cy="11"
          r={r}
          fill="none"
          strokeWidth="2"
          strokeLinecap="round"
          className={cn(ratio < 0.25 ? "stroke-[var(--state-fail)]" : "stroke-[var(--state-wait)]")}
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - ratio)}
          style={{ transition: "stroke-dashoffset 250ms linear" }}
        />
      </svg>
      <span className="num text-[0.625rem] text-muted-foreground">{Math.ceil(left)}s</span>
    </span>
  )
}

const listing = (l: unknown) => (Array.isArray(l) ? `${agentName(String(l[0]))} ${l[1]}` : "—")

export function RequestPanel({
  request,
  reviewer,
  onAnswer,
}: {
  request: HumanRequest
  reviewer: string
  onAnswer: (requestId: string, decision: "approve" | "deny") => void
}) {
  const started = useRef(Date.now())
  const [sent, setSent] = useState<"approve" | "deny" | null>(null)
  const p = request.payload ?? {}
  const checks: string[] = Array.isArray(p.failed_checks) ? p.failed_checks : []
  const note = typeof p.note === "string" ? p.note : ""
  const llmWarning = /llm|external model|tokenized text/i.test(note)
  const timeout = typeof p.timeout_s === "number" ? p.timeout_s : 120

  const answer = (decision: "approve" | "deny") => {
    setSent(decision)
    onAnswer(request.request_id, decision)
  }

  return (
    <div className="mt-2 flex flex-col gap-2.5 rounded-xl border border-[var(--state-wait)]/35 bg-[var(--state-wait)]/6 p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[0.6875rem] font-semibold tracking-wide text-[var(--state-wait)] uppercase">
          {String(request.kind).replace(/_/g, " ")}
        </span>
        <Countdown seconds={timeout} startedAt={started.current} />
      </div>

      {p.from && p.to && (
        <div className="num flex flex-wrap items-center gap-1.5 text-[0.6875rem]">
          <span className="rounded bg-muted px-1.5 py-0.5">{listing(p.from)}</span>
          <span className="text-muted-foreground">→</span>
          <span className="rounded bg-brand/15 px-1.5 py-0.5 text-brand">{listing(p.to)}</span>
        </div>
      )}

      {typeof p.resource === "string" && (
        <p className="text-[0.6875rem] leading-relaxed text-muted-foreground">
          wants <span className="num">{p.resource}</span>
          {typeof p.data_class === "string" && <> · <span className="num">{p.data_class}</span></>}
        </p>
      )}

      {checks.map((c, i) => (
        <p key={i} className="text-[0.6875rem] leading-relaxed text-foreground/80">
          {c}
        </p>
      ))}

      {typeof p.reason === "string" && p.reason && (
        <p className="text-[0.6875rem] leading-relaxed text-foreground/80">{p.reason}</p>
      )}

      {typeof p.extra_cost === "number" && (
        <p className="num text-[0.6875rem] text-muted-foreground">+{p.extra_cost} cost</p>
      )}

      {llmWarning && (
        <p className="flex items-start gap-1.5 rounded-lg bg-[var(--state-wait)]/12 p-2 text-[0.6875rem] leading-relaxed text-[var(--state-wait)]">
          <TriangleAlertIcon className="mt-px size-3 shrink-0" />
          {note}
        </p>
      )}

      <div className="flex flex-col gap-1">
        <div className="flex gap-1.5">
          <button
            type="button"
            disabled={sent !== null}
            onClick={() => answer("approve")}
            className="flex-1 rounded-lg bg-[var(--state-done)] px-2 py-1.5 text-[0.6875rem] font-semibold text-white transition-all hover:brightness-110 active:scale-[0.98] disabled:opacity-40"
          >
            Approve
          </button>
          <button
            type="button"
            disabled={sent !== null}
            onClick={() => answer("deny")}
            className="flex-1 rounded-lg bg-muted px-2 py-1.5 text-[0.6875rem] font-semibold text-foreground transition-all hover:bg-accent active:scale-[0.98] disabled:opacity-40"
          >
            Deny
          </button>
        </div>
        <span className="num text-center text-[0.625rem] text-muted-foreground/70">
          as {reviewer}
        </span>
      </div>
    </div>
  )
}
