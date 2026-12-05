import { motion } from "motion/react"
import type { Investigation } from "@/lib/api"
import { Redacted } from "./Redacted"

const MARKER = " Further investigation requested: "

export function QuestionBubble({
  investigation,
  askedAt,
}: {
  investigation: Investigation
  askedAt: Date
}) {
  const who = investigation.requester || "analyst"
  const initial = who.replace(/^[^a-z0-9]*/i, "").charAt(0).toUpperCase() || "A"

  const objective = investigation.objective ?? ""
  const idx = investigation.parent_id ? objective.indexOf(MARKER) : -1
  const note = idx > 0 ? objective.slice(idx + MARKER.length).trim() : ""
  const quoted = idx > 0 && note ? objective.slice(0, idx) : null
  const message = note || (idx > 0 ? objective.slice(0, idx) : objective)

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
      className="flex max-w-[70%] items-start gap-3"
    >
      <span
        className="grid size-8 shrink-0 place-items-center rounded-full text-[0.8125rem] font-semibold"
        style={{ backgroundColor: "color-mix(in srgb, #f472a6 22%, transparent)", color: "#f9a8c8" }}
        aria-hidden
      >
        {initial}
      </span>
      <div className="min-w-0 rounded-xl rounded-tl-[4px] bg-panel px-3.5 py-2.5 ring-1 ring-border">
        <span className="text-[0.8125rem] font-semibold" style={{ color: "#f9a8c8" }}>
          {who}
        </span>
        {quoted && (
          <div className="mt-1.5 rounded-md border-l-2 bg-black/20 py-1.5 pr-2 pl-2.5" style={{ borderColor: "#f472a6" }}>
            <span className="block text-[0.6875rem] font-medium" style={{ color: "#f9a8c8" }}>
              Original question
            </span>
            <Redacted
              text={quoted}
              className="mt-0.5 block text-[0.75rem] leading-relaxed text-muted-foreground"
            />
          </div>
        )}
        <Redacted text={message} className="mt-1 block text-[0.9375rem] leading-relaxed" />
        <span className="mt-1.5 block text-right text-[0.6875rem] text-muted-foreground/70">
          {askedAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
        </span>
      </div>
    </motion.div>
  )
}
