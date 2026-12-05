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

const APPROACH_MS = 520
const RIDE_MS = 1000
const SETTLE_MS = 380

const ORDER = Object.fromEntries(COLUMNS.map((c, i) => [c, i])) as Record<ColumnId, number>

/**
 * Holds a displayed layout alongside the true one and lets the board catch up one
 * card at a time, so a burst of events is still watchable hop by hop.
 */
export function useMoveQueue(trueCards: BoardCard[]) {
  const shown = useRef(new Map<string, ColumnId>())
  const started = useRef(false)
  const busy = useRef(false)
  const [move, setMove] = useState<Move | null>(null)
  const [, setTick] = useState(0)
  const latest = useRef(trueCards)
  latest.current = trueCards

  if (!started.current && trueCards.length) {
    for (const c of trueCards) shown.current.set(c.id, c.column)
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
          shown.current.set(c.id, c.column)
          dirty = true
        }
      }
      if (dirty) setTick((t) => t + 1)

      const target = cards
        .filter((c) => shown.current.get(c.id) !== c.column)
        .sort((a, b) => ORDER[a.column] - ORDER[b.column])[0]
      if (!target) return

      busy.current = true
      setMove({ id: target.id, from: shown.current.get(target.id)!, to: target.column, phase: "approach" })

      after(APPROACH_MS, () => {
        shown.current.set(target.id, target.column)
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
  return { cards, move }
}
