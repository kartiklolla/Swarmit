import { useEffect, useRef, useState } from "react"
import { AnimatePresence, motion } from "motion/react"
import { ArrowUpIcon } from "lucide-react"
import { Mascot } from "@/components/Mascot"
import { cn } from "@/lib/utils"

const STATUSES = [
  "Reading the objective",
  "Scanning the bazaar",
  "Scoring candidates",
  "Assembling the swarm",
]

function useTypewriter(text: string, start: boolean, cps = 34) {
  const [shown, setShown] = useState("")
  useEffect(() => {
    if (!start || !text) return setShown("")
    setShown("")
    let i = 0
    const id = window.setInterval(() => {
      i += 1
      setShown(text.slice(0, i))
      if (i >= text.length) window.clearInterval(id)
    }, 1000 / cps)
    return () => window.clearInterval(id)
  }, [text, start, cps])
  return shown
}

interface ChatCardProps {
  example: string
  value: string
  onChange: (v: string) => void
  onSubmit: () => void
  busy: boolean
}

export function ChatCard({ example, value, onChange, onSubmit, busy }: ChatCardProps) {
  const [statusIndex, setStatusIndex] = useState(0)
  const [elapsed, setElapsed] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const typed = useTypewriter(example, Boolean(example))

  useEffect(() => {
    const id = window.setInterval(() => setStatusIndex((i) => (i + 1) % STATUSES.length), 2800)
    return () => window.clearInterval(id)
  }, [])

  useEffect(() => {
    const id = window.setInterval(() => setElapsed((s) => s + 1), 1000)
    return () => window.clearInterval(id)
  }, [])

  return (
    <motion.div
      initial={{ opacity: 0, y: 26, scale: 0.985 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ duration: 0.62, delay: 0.24, ease: [0.22, 1, 0.36, 1] }}
      className="dark flex min-h-[18rem] flex-col gap-5 rounded-[1.75rem] bg-[#121214] p-6 text-[#ececed] shadow-[0_30px_70px_-30px_rgba(20,18,12,.55)] ring-1 ring-white/8"
    >
      <div className="flex items-start gap-3.5">
        <span className="mt-0.5 grid size-10 shrink-0 place-items-center rounded-full bg-white/6 ring-1 ring-white/10">
          <Mascot size={24} />
        </span>
        <div className="flex min-w-0 flex-col gap-0.5 pt-0.5">
          <span className="text-[0.9375rem] font-semibold tracking-tight">Orchestrator</span>
          <div className="flex items-baseline gap-2 text-[0.8125rem]">
            <AnimatePresence mode="wait">
              <motion.span
                key={statusIndex}
                initial={{ opacity: 0, y: 5 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -5 }}
                transition={{ duration: 0.28 }}
                className="shimmer-text"
              >
                {STATUSES[statusIndex]}
              </motion.span>
            </AnimatePresence>
            <span className="num text-[0.75rem] text-white/35">{elapsed}s</span>
          </div>
        </div>
      </div>

      <div className="flex min-h-[4.5rem] justify-end">
        <AnimatePresence>
          {typed && (
            <motion.p
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.3 }}
              className="max-w-[88%] rounded-[1.25rem] rounded-br-md bg-white/8 px-4 py-3 text-[0.875rem] leading-relaxed text-white/80"
            >
              {typed}
              <span className="ml-0.5 inline-block h-[1em] w-px translate-y-[0.15em] animate-pulse bg-white/60" />
            </motion.p>
          )}
        </AnimatePresence>
      </div>

      <form
        className="mt-auto flex items-center gap-2 rounded-2xl bg-white/5 p-1.5 pl-4 ring-1 ring-white/10 transition-shadow focus-within:ring-2 focus-within:ring-brand/70"
        onSubmit={(e) => {
          e.preventDefault()
          onSubmit()
        }}
      >
        <input
          ref={inputRef}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder="Describe the incident…"
          aria-label="Describe the incident"
          className="min-w-0 flex-1 bg-transparent py-2.5 text-[0.875rem] text-white placeholder:text-white/30 focus:outline-none"
        />
        <button
          type="submit"
          disabled={busy || value.trim().length < 3}
          aria-label="Start the investigation"
          className={cn(
            "grid size-9 shrink-0 place-items-center rounded-xl bg-brand text-white transition-all",
            "hover:brightness-110 active:scale-95 disabled:cursor-not-allowed disabled:bg-white/10 disabled:text-white/30",
          )}
        >
          <ArrowUpIcon className={cn("size-4", busy && "animate-pulse")} />
        </button>
      </form>
    </motion.div>
  )
}
