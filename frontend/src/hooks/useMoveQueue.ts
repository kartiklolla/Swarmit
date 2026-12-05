import { useEffect, useRef, useState } from "react"
import type { BoardCard, ColumnId } from "@/lib/board"
import { COLUMNS } from "@/lib/board"

export type MovePhase = "approach" | "ride" | "settle"

export interface Move {
  id: string
  from: ColumnId
  to: ColumnId
  phase: MovePhase
}

const APPROACH_MS = 360
const RIDE_MS = 700
const SETTLE_MS = 240

const RANK: Record<ColumnId, number> = { bazaar: 0, picked: 1, working: 2, needs: 3, done: 4 }

/**
 * One hop at a time along bazaar -> picked -> working -> done, so a card that the
 * backend finished in milliseconds is still seen being hired and doing the work.
 * "needs you" is only entered when that is really where the card belongs, and any
 * move backwards (a swap, a quarantine) goes straight there.
 */
function stepToward(from: ColumnId, to: ColumnId): ColumnId {
  if (from === to) return to
  if (RANK[to] < RANK[from]) return to
  const path: ColumnId[] = ["bazaar", "picked", "working", "needs", "done"]
  for (const c of path) {
    if (RANK[c] <= RANK[from]) continue
    if (c === "needs" && to !== "needs") continue
    return RANK[c] <= RANK[to] ? c : to
  }
  return to
}

const ORDER = Object.fromEntries(COLUMNS.map((c, i) => [c, i])) as Record<ColumnId, number>

/**
 * Holds a displayed layout alongside the true one and lets the board catch up one
 * card at a time, so a burst of events is still watchable hop by hop.
 */
export function useMoveQueue(trueCards: BoardCard[], snap = false) {
  const shown = useRef(new Map<string, ColumnId>())
  const started = useRef(false)
  const busy = useRef(false)
  const [move, setMove] = useState<Move | null>(null)
  const [, setTick] = useState(0)
  const latest = useRef(trueCards)
  latest.current = trueCards

  // First paint snaps only for a run that is already over; a live run starts every
  // card in the Bazaar so the viewer sees it get hired.
  if (!started.current && trueCards.length) {
    for (const c of trueCards) shown.current.set(c.id, snap ? c.column : "bazaar")
    started.current = true
  }

  useEffect(() => {
    let cancelled = false
    const timers = new Set<number>()
    const after = (ms: number, fn: () => void) => {
      const t = window.setTimeout(() => {
        timers.delete(t)
        if (!cancelled) fn()
      }, ms)
      timers.add(t)
    }

    const next = () => {
      if (cancelled || busy.current) return
      const cards = latest.current
      const live = new Set(cards.map((c) => c.id))
      let dirty = false
      for (const id of [...shown.current.keys()]) {
        if (!live.has(id)) {
          shown.current.delete(id)
          dirty = true
        }
      }
      for (const c of cards) {
        if (!shown.current.has(c.id)) {
          shown.current.set(c.id, c.kind === "gap" ? c.column : "bazaar")
          dirty = true
        }
      }
      if (dirty) setTick((t) => t + 1)

      const target = cards
        .filter((c) => shown.current.get(c.id) !== c.column)
        .sort((a, b) => ORDER[a.column] - ORDER[b.column])[0]
      if (!target) return

      busy.current = true
      const from = shown.current.get(target.id)!
      const hop = stepToward(from, target.column)
      setMove({ id: target.id, from, to: hop, phase: "approach" })

      after(APPROACH_MS, () => {
        shown.current.set(target.id, hop)
        setTick((t) => t + 1)
        setMove((m) => (m ? { ...m, phase: "ride" } : m))
        after(RIDE_MS, () => {
          setMove((m) => (m ? { ...m, phase: "settle" } : m))
          after(SETTLE_MS, () => {
            setMove(null)
            busy.current = false
            next()
          })
        })
      })
    }

    const poll = window.setInterval(next, 200)
    next()
    return () => {
      cancelled = true
      busy.current = false
      window.clearInterval(poll)
      timers.forEach(window.clearTimeout)
    }
  }, [])

  const cards = trueCards.map((c) => ({ ...c, column: shown.current.get(c.id) ?? c.column }))
  /** Every card has reached its real column and nothing is in flight. */
  const settled = move === null && trueCards.every((c) => shown.current.get(c.id) === c.column)
  return { cards, move, settled }
}
