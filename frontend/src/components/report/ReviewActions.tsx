import { motion } from "motion/react"
import { Link } from "react-router-dom"
import { CheckIcon, Loader2Icon, SearchIcon, XIcon } from "lucide-react"
import type { Investigation } from "@/lib/api"
import { shortHash } from "@/lib/catalog"

export type Decision = "approve" | "reject" | "further"

const FADE = {
  initial: { opacity: 0, y: 8 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -8 },
  transition: { duration: 0.28, ease: [0.22, 1, 0.36, 1] as const },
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
  onDecide: (decision: Decision) => void
}) {
  return (
    <div className="flex flex-col items-center gap-2.5">
      <motion.div {...FADE} className="flex flex-wrap items-center justify-center gap-2.5">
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
          onClick={() => onDecide("further")}
          className="inline-flex h-11 items-center gap-2 rounded-full border border-border px-5 text-[0.875rem] font-medium transition-colors hover:bg-accent disabled:opacity-50"
        >
          {busy === "further" ? (
            <Loader2Icon className="size-4 animate-spin" />
          ) : (
            <SearchIcon className="size-4" />
          )}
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
    <motion.p {...FADE} className="text-center text-[0.8125rem] text-muted-foreground">
      This investigation is closed.
    </motion.p>
  )
}
