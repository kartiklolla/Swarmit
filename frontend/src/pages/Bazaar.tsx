import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { Link, useNavigate, useParams } from "react-router-dom"
import { AnimatePresence, LayoutGroup, animate, motion, useMotionValue } from "motion/react"
import { ArrowRightIcon } from "lucide-react"
import { AgentCard } from "@/components/board/AgentCard"
import { Column } from "@/components/board/Column"
import { RequestPanel } from "@/components/board/RequestPanel"
import { TopBar } from "@/components/board/TopBar"
import { WhyPanel } from "@/components/board/WhyPanel"
import { Mascot } from "@/components/Mascot"
import { useInvestigation } from "@/hooks/useInvestigation"
import { useMoveQueue } from "@/hooks/useMoveQueue"
import { COLUMNS, deriveBoard, type ColumnId } from "@/lib/board"
import { api } from "@/lib/api"
import type { AgentRow } from "@/lib/api"
import { MOCK_AGENTS, MOCK_ID } from "@/mock/demo"

const MASCOT_H = 26
const MASCOT_W = Math.round((MASCOT_H * 13) / 15)

const EMPTY: Record<ColumnId, string> = {
  bazaar: "No listings.",
  picked: "Nobody hired yet.",
  working: "Nothing running.",
  needs: "Nothing waiting on you.",
  done: "No results yet.",
}

function useOffline() {
  const [agents, setAgents] = useState<AgentRow[]>([])
  useEffect(() => {
    let cancelled = false
    api.agents().then(
      (rows) => !cancelled && setAgents(rows),
      () => undefined,
    )
    return () => {
      cancelled = true
    }
  }, [])
  return agents
}

export default function Bazaar() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const [reviewer, setReviewer] = useState("reviewer.raj")
  const [collapsed, setCollapsed] = useState(false)
  const [focused, setFocused] = useState<string | null>(null)

  const live = useInvestigation(id, reviewer)
  const standalone = useOffline()

  useEffect(() => {
    if (id === MOCK_ID) return
    api.info().then(
      (i) => setReviewer(i.demo_users?.reviewer ?? "reviewer.raj"),
      () => undefined,
    )
  }, [id])

  const agents = useMemo(() => {
    if (live.agents.length) return live.agents
    if (id === MOCK_ID) return MOCK_AGENTS
    return standalone
  }, [live.agents, standalone, id])

  const trueCards = useMemo(
    () => deriveBoard(agents, live.investigation, live.events).cards,
    [agents, live.investigation, live.events],
  )
  const settledOnLoad = useRef<boolean | null>(null)
  if (settledOnLoad.current === null && live.investigation) {
    settledOnLoad.current = ["IN_REVIEW", "DISSOLVED", "HALTED"].includes(live.investigation.state)
  }
  const { cards, move, settled } = useMoveQueue(trueCards, settledOnLoad.current ?? false)

  const byColumn = useMemo(() => {
    const out = Object.fromEntries(COLUMNS.map((c) => [c, [] as typeof cards])) as Record<
      ColumnId,
      typeof cards
    >
    for (const card of cards) out[card.column].push(card)
    return out
  }, [cards])

  const boardRef = useRef<HTMLDivElement>(null)
  const cardRefs = useRef(new Map<string, HTMLElement>())
  const columnRefs = useRef(new Map<ColumnId, HTMLDivElement>())
  const mx = useMotionValue(0)
  const my = useMotionValue(0)
  const [activeColumn, setActiveColumn] = useState<ColumnId>("bazaar")

  const cardPoint = useCallback((cardId: string) => {
    const board = boardRef.current
    const el = cardRefs.current.get(cardId)
    if (!board || !el) return null
    const b = board.getBoundingClientRect()
    const r = el.getBoundingClientRect()
    return { x: r.left - b.left + r.width / 2 - MASCOT_W / 2, y: r.top - b.top - MASCOT_H - 4 }
  }, [])

  const columnPoint = useCallback((column: ColumnId) => {
    const board = boardRef.current
    const el = columnRefs.current.get(column)
    if (!board || !el) return null
    const b = board.getBoundingClientRect()
    const r = el.getBoundingClientRect()
    return { x: r.right - b.left - 54, y: r.top - b.top + 8 }
  }, [])

  useEffect(() => {
    if (move) return
    const p = columnPoint(activeColumn)
    if (!p) return
    const a = animate(mx, p.x, { type: "spring", stiffness: 55, damping: 18 })
    const b = animate(my, p.y, { type: "spring", stiffness: 55, damping: 18 })
    return () => {
      a.stop()
      b.stop()
    }
  }, [move, activeColumn, columnPoint, mx, my])

  useEffect(() => {
    if (!move) return
    if (move.phase === "approach") {
      const p = cardPoint(move.id)
      if (!p) return
      const a = animate(mx, p.x, { type: "spring", stiffness: 70, damping: 20 })
      const b = animate(my, p.y, { type: "spring", stiffness: 70, damping: 20 })
      return () => {
        a.stop()
        b.stop()
      }
    }
    if (move.phase === "ride") {
      let raf = 0
      const follow = () => {
        const p = cardPoint(move.id)
        if (p) {
          mx.set(mx.get() + (p.x - mx.get()) * 0.18)
          my.set(my.get() + (p.y - my.get()) * 0.18)
        }
        raf = requestAnimationFrame(follow)
      }
      raf = requestAnimationFrame(follow)
      return () => cancelAnimationFrame(raf)
    }
    setActiveColumn(move.to)
  }, [move, cardPoint, mx, my])

  const requestFor = useCallback(
    (capability: string | null) =>
      (live.investigation?.open_requests ?? []).find(
        (r) => r.kind !== "final_review" && r.payload?.capability === capability,
      ) ?? null,
    [live.investigation],
  )

  const state = live.investigation?.state ?? null
  const noInvestigation = !id
  const reportReady =
    state === "IN_REVIEW" || (state === "DISSOLVED" && Boolean(live.investigation?.insight))

  // Hand over to the report only once the board has finished showing every hop,
  // otherwise a fast backend yanks the viewer away mid-animation.
  useEffect(() => {
    if (!id || state !== "IN_REVIEW" || !settled) return
    const key = `report-seen-${id}`
    if (sessionStorage.getItem(key)) return
    sessionStorage.setItem(key, "1")
    const t = window.setTimeout(() => navigate(`/report/${id}`), 1800)
    return () => window.clearTimeout(t)
  }, [id, state, settled, navigate])

  return (
    <div className="dark flex h-dvh flex-col bg-background text-foreground">
      <TopBar
        state={state}
        objective={live.investigation?.objective ?? ""}
        decisionHash={live.investigation?.decision_hash ?? null}
        streaming={live.streaming}
        mock={id === MOCK_ID}
      />

      <AnimatePresence>
        {reportReady && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            className="shrink-0 overflow-hidden border-b border-brand/30 bg-brand/10"
          >
            <button
              type="button"
              onClick={() => navigate(`/report/${id}`)}
              className="flex w-full items-center gap-2 px-5 py-2 text-left text-[0.8125rem] font-medium text-brand transition-colors hover:bg-brand/10"
            >
              {state === "IN_REVIEW" ? "Insight ready for review" : "View report"}
              <span className="text-brand/80">· Open report →</span>
            </button>
          </motion.div>
        )}
      </AnimatePresence>

      <div className="flex min-h-0 flex-1">
        <WhyPanel
          investigation={live.investigation}
          agents={agents}
          events={live.events}
          focused={focused}
          collapsed={collapsed}
          onToggle={() => setCollapsed((c) => !c)}
        />

        <div className="min-w-0 flex-1 overflow-x-auto overflow-y-hidden">
          <div ref={boardRef} className="relative flex h-full min-w-[58.75rem]">
            <LayoutGroup>
              <div className="grid h-full min-w-0 flex-1 grid-cols-5 grid-rows-1">
                {COLUMNS.map((column) => (
                  <Column
                    key={column}
                    id={column}
                    count={byColumn[column].length}
                    registerRef={(el) => {
                      if (el) columnRefs.current.set(column, el)
                      else columnRefs.current.delete(column)
                    }}
                    empty={
                      <p className="px-1 py-14 text-center text-[0.6875rem] text-muted-foreground/60">
                        {noInvestigation && column !== "bazaar"
                          ? "Nothing here yet — start an investigation."
                          : EMPTY[column]}
                      </p>
                    }
                  >
                    {byColumn[column].map((card) => (
                      <div
                        key={card.id}
                        ref={(el) => {
                          if (el) cardRefs.current.set(card.id, el)
                          else cardRefs.current.delete(card.id)
                        }}
                      >
                        <AgentCard
                          card={card}
                          lifted={move?.id === card.id}
                          onSelect={setFocused}
                        >
                          {column === "needs" && card.kind === "agent" && requestFor(card.capability) && (
                            <RequestPanel
                              request={requestFor(card.capability)!}
                              reviewer={reviewer}
                              onAnswer={live.answer}
                            />
                          )}
                        </AgentCard>
                      </div>
                    ))}
                  </Column>
                ))}
              </div>
            </LayoutGroup>

            <motion.div
              className="pointer-events-none absolute top-0 left-0 z-40"
              style={{ x: mx, y: my, width: MASCOT_W, height: MASCOT_H }}
            >
              <Mascot size={MASCOT_H} bob={!move} alert={state === "AWAITING_HUMAN"} />
            </motion.div>
          </div>
        </div>
      </div>

      {noInvestigation && (
        <div className="flex shrink-0 items-center gap-3 border-t border-border bg-panel px-5 py-3">
          <p className="flex-1 text-[0.8125rem] text-muted-foreground">
            No investigation open. Every listing in the marketplace is shown in the Bazaar column.
          </p>
          <Link
            to="/bazaar/mock"
            className="rounded-lg px-3 py-1.5 text-[0.8125rem] font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
          >
            Replay the demo
          </Link>
          <Link
            to="/"
            className="inline-flex items-center gap-1.5 rounded-lg bg-brand px-3 py-1.5 text-[0.8125rem] font-medium text-white transition-all hover:brightness-110 active:scale-[0.98]"
          >
            Start one
            <ArrowRightIcon className="size-3.5" />
          </Link>
        </div>
      )}
    </div>
  )
}
