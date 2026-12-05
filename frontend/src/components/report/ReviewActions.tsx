import { useRef, useState } from "react"
import { AnimatePresence, motion } from "motion/react"
import { Link } from "react-router-dom"
import { CheckIcon, Loader2Icon, SearchIcon, XIcon } from "lucide-react"
import { Textarea } from "@/components/ui/textarea"
import type { Investigation } from "@/lib/api"
import { shortHash } from "@/lib/catalog"
import { cn } from "@/lib/utils"

export type Decision = "approve" | "reject" | "further"

const FADE = {
  initial: { opacity: 0, y: 8 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -8 },
  transition: { duration: 0.28, ease: [0.22, 1, 0.36, 1] as const },
}

function suggestions(investigation: Investigation): string[] {
  const insight = investigation.insight as any
  const out: string[] = []
  for (const q of (insight?.open_questions ?? []) as string[]) out.push(q)
  for (const g of (insight?.gaps ?? []) as any[]) {
    const what = g?.capability ?? g?.type
    if (what) out.push(`Close the ${g?.kind} gap on ${what}.`)
  }
  return [...new Set(out)].slice(0, 4)
}

export function ReviewActions({
  investigation,
  reviewer,
  busy,
  onDecide,
}: {
  investigation: Investigation
  reviewer: string
  busy: Decision | null
  onDecide: (decision: Decision, note?: string) => void
}) {
  const [composing, setComposing] = useState(false)
  const [note, setNote] = useState("")
  const [error, setError] = useState("")
  const ref = useRef<HTMLTextAreaElement>(null)
  const chips = suggestions(investigation)

  const send = () => {
    if (!note.trim()) {
      setError("Say what the swarm should look into.")
      return
    }
    setError("")
    onDecide("further", note.trim())
  }

  return (
    <div className="flex flex-col items-center gap-2.5">
      <AnimatePresence mode="wait">
        {!composing ? (
          <motion.div key="buttons" {...FADE} className="flex flex-wrap items-center justify-center gap-2.5">
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => onDecide("approve")}
              className="inline-flex h-11 items-center gap-2 rounded-full bg-[var(--state-done)] px-5 text-[0.875rem] font-semibold text-black transition-all hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
            >
              {busy === "approve" ? (
                <Loader2Icon className="size-4 animate-spin" />
              ) : (
                <CheckIcon className="size-4" />
              )}
              Accept
            </button>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => {
                setComposing(true)
                window.setTimeout(() => ref.current?.focus(), 60)
              }}
              className="inline-flex h-11 items-center gap-2 rounded-full border border-border px-5 text-[0.875rem] font-medium transition-colors hover:bg-accent disabled:opacity-50"
            >
              <SearchIcon className="size-4" />
              Investigate further
            </button>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => onDecide("reject")}
              className="inline-flex h-11 items-center gap-2 rounded-full px-5 text-[0.875rem] font-medium text-[var(--state-fail)] transition-colors hover:bg-[var(--state-fail)]/10 disabled:opacity-50"
            >
              {busy === "reject" ? (
                <Loader2Icon className="size-4 animate-spin" />
              ) : (
                <XIcon className="size-4" />
              )}
              Reject
            </button>
          </motion.div>
        ) : (
          <motion.div
            key="composer"
            {...FADE}
            className="flex w-full max-w-xl flex-col gap-2.5 rounded-2xl border border-border bg-panel p-3.5"
          >
            <label htmlFor="further-note" className="text-[0.8125rem] font-medium">
              What should the swarm dig into?
            </label>
            <Textarea
              id="further-note"
              ref={ref}
              value={note}
              onChange={(e) => {
                setNote(e.target.value)
                if (error) setError("")
              }}
              rows={3}
              placeholder="e.g. check whether Northwind Archive received the same records"
              aria-invalid={Boolean(error) || undefined}
              className="text-[0.875rem]"
            />
            {error && <span className="text-[0.75rem] text-[var(--state-fail)]">{error}</span>}
            {chips.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {chips.map((c, i) => (
                  <button
                    key={i}
                    type="button"
                    onClick={() => setNote((v) => (v ? `${v.trim()} ${c}` : c))}
                    title={c}
                    className="max-w-[18rem] truncate rounded-full bg-muted px-2.5 py-1 text-[0.6875rem] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                  >
                    {c}
                  </button>
                ))}
              </div>
            )}
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={busy !== null}
                onClick={send}
                className="inline-flex h-9 items-center gap-2 rounded-full bg-brand px-4 text-[0.8125rem] font-semibold text-white transition-all hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
              >
                {busy === "further" && <Loader2Icon className="size-3.5 animate-spin" />}
                Send to the swarm
              </button>
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => {
                  setComposing(false)
                  setError("")
                }}
                className="h-9 rounded-full px-3 text-[0.8125rem] text-muted-foreground transition-colors hover:text-foreground"
              >
                Cancel
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      <span className="num text-[0.6875rem] text-muted-foreground/70">
        Reviewing as {reviewer} · bound to report {shortHash(investigation.insight_hash, 6)}…
      </span>
    </div>
  )
}

export function Outcome({ investigation, by }: { investigation: Investigation; by: string }) {
  const verdict = investigation.verdict
  if (verdict === "reject") {
    return (
      <motion.div
        {...FADE}
        className="mx-auto flex max-w-md flex-col items-center gap-2.5 rounded-2xl border border-border bg-panel p-5 text-center"
      >
        <h3 className="text-[0.9375rem] font-semibold">Sorry, this didn't answer your question.</h3>
        <p className="text-[0.8125rem] leading-relaxed text-muted-foreground">
          The report was rejected. The swarm is dissolved and every access grant revoked.
        </p>
        <Link
          to="/"
          className="mt-1 inline-flex h-10 items-center rounded-full bg-brand px-5 text-[0.8125rem] font-semibold text-white transition-all hover:brightness-110 active:scale-[0.98]"
        >
          Start a new investigation
        </Link>
      </motion.div>
    )
  }

  if (verdict === "approve") {
    const extras = [
      investigation.audit_verified ? "audit verified" : null,
      investigation.sealed ? "sealed" : null,
    ].filter(Boolean)
    return (
      <motion.p
        {...FADE}
        className="flex items-center justify-center gap-2 text-[0.875rem] text-[var(--state-done)]"
      >
        <CheckIcon className="size-4 shrink-0" />
        <span>
          Accepted by {by} · swarm dissolved
          {extras.length ? ` · ${extras.join(" · ")}` : ""}
        </span>
      </motion.p>
    )
  }

  return (
    <motion.p {...FADE} className={cn("text-center text-[0.8125rem] text-muted-foreground")}>
      This investigation is closed.
    </motion.p>
  )
}
