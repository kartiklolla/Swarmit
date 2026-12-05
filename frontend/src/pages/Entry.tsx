import { useEffect, useState } from "react"
import { useNavigate } from "react-router-dom"
import { motion } from "motion/react"
import { AGENTS_FALLBACK, APP_TAGLINE, INCIDENTS_INVESTIGATED, LEVELS_PER_AGENT } from "@/brand"
import { ChatCard } from "@/components/entry/ChatCard"
import { Navbar } from "@/components/entry/Navbar"
import { Stats } from "@/components/entry/Stats"
import { api, reportError } from "@/lib/api"
import type { Info } from "@/lib/api"

const DESCRIPTION =
  "No forms, no playbooks. Describe the incident in plain English. Our orchestrator hires the " +
  "best-scoring specialists from the AgentBazaar, every claim comes back with a citation, and " +
  "nothing ships without a human sign-off."

const WORDS_LINE_1 = ["Vendor", "breached?"]

/** The four demo beats from docs/UI_GUIDE.md §7, keyed by the scenario ids in data/scenarios.yaml. */
const DEMOS: Array<{ id: string; label: string; beat: string }> = [
  { id: "S1", label: "Vendor breach", beat: "swarm forms · fourth party recruited mid-run · regulatory gap" },
  { id: "S2", label: "Subcontracting", beat: "contract depth falls short · human approves an upgrade" },
  { id: "S3", label: "Records held", beat: "QuickCount grabs restricted data · quarantined · swapped out" },
  { id: "S4", label: "Who got DOB", beat: "transfer scan runs over budget · swapped for TransferLog-O" },
]

const FALLBACK_EXAMPLES: Record<string, string> = {
  S1:
    "Cobalt Data Services reported a security incident on 3 Feb. What is our exposure, " +
    "did Cobalt meet its obligations, and are our controls adequate?",
  S2: "Can PrintNest subcontract, and how fast must it notify us of a breach?",
  S3: "How many of our customers' records does Cobalt hold, by data type?",
  S4: "Has any other vendor received customer date-of-birth data in the last 12 months?",
}

export default function Entry() {
  const navigate = useNavigate()
  const [info, setInfo] = useState<Info | null>(null)
  const [llm, setLlm] = useState<boolean | null>(null)
  const [agentCount, setAgentCount] = useState(AGENTS_FALLBACK)
  const [value, setValue] = useState("")
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    api.info().then(
      (i) => !cancelled && setInfo(i),
      () => undefined,
    )
    api.health().then(
      (h) => !cancelled && setLlm(h.llm_configured),
      () => !cancelled && setLlm(false),
    )
    api.agents().then(
      (rows) => {
        if (cancelled) return
        const distinct = new Set(rows.map((r) => r.agent_id)).size
        if (distinct) setAgentCount(distinct)
      },
      () => undefined,
    )
    return () => {
      cancelled = true
    }
  }, [])

  const s1 = info?.example_objectives?.S1 ?? FALLBACK_EXAMPLES.S1

  async function start(objective: string) {
    if (objective.trim().length < 3 || busy) return
    setBusy(true)
    try {
      const { investigation_id } = await api.create(objective.trim(), info?.demo_users.requester)
      navigate(`/bazaar/${investigation_id}`)
    } catch (e) {
      reportError(e, "Could not start the investigation")
      setBusy(false)
    }
  }

  const submit = () => start(value)

  const objectiveFor = (id: string) =>
    info?.example_objectives?.[id] ?? FALLBACK_EXAMPLES[id] ?? ""

  return (
    <div className="flex min-h-dvh flex-col bg-background">
      <Navbar llm={llm} />
      <main className="mx-auto grid w-full max-w-[82rem] flex-1 grid-cols-1 items-center gap-10 px-6 pt-28 pb-10 lg:grid-cols-[minmax(0,1.08fr)_minmax(0,0.92fr)] lg:gap-14 lg:pt-26">
        <div className="flex flex-col gap-6">
          <motion.span
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.45, ease: [0.22, 1, 0.36, 1] }}
            className="inline-flex w-fit items-center gap-2 rounded-full bg-panel px-4 py-2 text-[0.8125rem] font-medium tracking-tight text-foreground/75 ring-1 ring-black/5"
          >
            <span className="size-1.5 rounded-full bg-brand" aria-hidden />
            {APP_TAGLINE}
          </motion.span>

          <h1 className="display text-[clamp(2.75rem,6.1vw,5.5rem)]">
            <span className="flex flex-wrap gap-x-[0.28em]">
              {WORDS_LINE_1.map((word, i) => (
                <motion.span
                  key={word}
                  initial={{ opacity: 0, y: "0.3em" }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.38, delay: 0.06 + i * 0.09, ease: [0.22, 1, 0.36, 1] }}
                  className="inline-block"
                >
                  {word}
                </motion.span>
              ))}
            </span>
            <motion.span
              initial={{ opacity: 0, y: "0.22em", scaleX: 0.93 }}
              animate={{ opacity: 1, y: 0, scaleX: 1 }}
              transition={{ duration: 0.38, delay: 0.26, ease: [0.22, 1, 0.36, 1] }}
              style={{ transformOrigin: "left center" }}
              className="mt-[0.1em] inline-block rounded-[0.26em] bg-brand px-[0.2em] pt-[0.13em] pb-[0.09em] text-brand-foreground"
            >
              Swarm it.
            </motion.span>
          </h1>

          <motion.p
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, delay: 0.5, ease: [0.22, 1, 0.36, 1] }}
            className="max-w-[46ch] text-[1rem] leading-[1.6] text-muted-foreground"
          >
            {DESCRIPTION}
          </motion.p>

          <Stats
            agents={agentCount}
            levels={LEVELS_PER_AGENT}
            incidents={INCIDENTS_INVESTIGATED}
          />

          <motion.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, delay: 0.86, ease: [0.22, 1, 0.36, 1] }}
            className="flex flex-col gap-2"
          >
            <span className="text-[0.6875rem] font-medium tracking-wide text-muted-foreground uppercase">
              Or run a demo
            </span>
            <div className="grid max-w-[34rem] grid-cols-1 gap-1.5 sm:grid-cols-2">
              {DEMOS.map((d, i) => (
                <button
                  key={d.id}
                  type="button"
                  disabled={busy}
                  onClick={() => start(objectiveFor(d.id))}
                  title={objectiveFor(d.id)}
                  className="group flex items-start gap-2.5 rounded-xl bg-panel px-3 py-2.5 text-left ring-1 ring-black/5 transition-all hover:ring-brand/40 active:scale-[0.99] disabled:opacity-50"
                >
                  <span className="num mt-px shrink-0 rounded bg-brand/12 px-1.5 py-0.5 text-[0.625rem] font-medium text-brand">
                    {i + 1}
                  </span>
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className="truncate text-[0.8125rem] font-medium">{d.label}</span>
                    <span className="truncate text-[0.6875rem] text-muted-foreground">{d.beat}</span>
                  </span>
                </button>
              ))}
            </div>
          </motion.div>
        </div>

        <ChatCard
          example={s1}
          value={value}
          onChange={setValue}
          onUseExample={() => setValue(s1)}
          onSubmit={submit}
          busy={busy}
        />
      </main>
    </div>
  )
}
