import { useCallback, useEffect, useRef, useState } from "react"
import { EVENT_TYPES, api, eventsUrl, reportError } from "@/lib/api"
import type { AgentRow, Investigation, SwarmEvent } from "@/lib/api"
import { MOCK_AGENTS, MOCK_FRAMES, MOCK_ID } from "@/mock/demo"

export interface Live {
  investigation: Investigation | null
  agents: AgentRow[]
  events: SwarmEvent[]
  streaming: boolean
  isMock: boolean
  answer: (requestId: string, decision: "approve" | "deny") => Promise<void>
}

const MOCK_TIMEOUT_MS = 30_000

function useMockDriver(active: boolean): Live {
  const [index, setIndex] = useState(0)
  const [branch, setBranch] = useState<"approve" | "deny" | null>(null)
  const [done, setDone] = useState(false)
  const branchRef = useRef<"approve" | "deny" | null>(null)
  const timers = useRef<number[]>([])

  const answer = useCallback(async (_requestId: string, decision: "approve" | "deny") => {
    branchRef.current = decision
    setBranch(decision)
  }, [])

  useEffect(() => {
    if (!active) return
    let cancelled = false
    let i = 0
    branchRef.current = null
    setIndex(0)
    setBranch(null)
    setDone(false)

    const push = (next: number) => {
      if (cancelled) return
      i = next
      setIndex(next)
    }

    const step = () => {
      if (cancelled) return
      if (i >= MOCK_FRAMES.length) {
        setDone(true)
        return
      }
      const frame = MOCK_FRAMES[i]
      if (frame.branch && frame.branch !== branchRef.current) {
        push(i + 1)
        timers.current.push(window.setTimeout(step, 0))
        return
      }
      push(i + 1)
      if (frame.awaits) {
        const deadline = window.setTimeout(() => {
          if (branchRef.current === null) answer(frame.awaits!, "deny")
        }, MOCK_TIMEOUT_MS)
        timers.current.push(deadline)
        const poll = window.setInterval(() => {
          if (cancelled) return window.clearInterval(poll)
          if (branchRef.current !== null) {
            window.clearInterval(poll)
            window.clearTimeout(deadline)
            timers.current.push(window.setTimeout(step, 300))
          }
        }, 120)
        timers.current.push(poll)
        return
      }
      timers.current.push(window.setTimeout(step, frame.hold))
    }

    timers.current.push(window.setTimeout(step, 600))
    return () => {
      cancelled = true
      timers.current.forEach((t) => {
        window.clearTimeout(t)
        window.clearInterval(t)
      })
      timers.current = []
    }
  }, [active, answer])

  const played = MOCK_FRAMES.slice(0, index).filter((f) => !f.branch || f.branch === branch)
  const last = played.at(-1)

  return {
    investigation: last?.investigation ?? null,
    agents: last?.agents ?? MOCK_AGENTS,
    events: played.map((f) => f.event),
    streaming: active && !done,
    isMock: true,
    answer,
  }
}

function useLive(id: string | undefined, reviewer: string): Live {
  const [investigation, setInvestigation] = useState<Investigation | null>(null)
  const [agents, setAgents] = useState<AgentRow[]>([])
  const [events, setEvents] = useState<SwarmEvent[]>([])
  const [streaming, setStreaming] = useState(false)
  const pending = useRef<number | null>(null)

  const refetch = useCallback(async () => {
    if (!id) return
    try {
      const [inv, rows] = await Promise.all([api.investigation(id), api.agents()])
      setInvestigation(inv)
      setAgents(rows)
    } catch (e) {
      reportError(e, "Could not load the investigation")
    }
  }, [id])

  useEffect(() => {
    let cancelled = false
    api.agents().then(
      (rows) => !cancelled && setAgents(rows),
      (e) => reportError(e, "Could not load the marketplace"),
    )
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    if (!id) return
    setEvents([])
    setInvestigation(null)
    refetch()

    const es = new EventSource(eventsUrl(id))
    setStreaming(true)
    const schedule = () => {
      if (pending.current !== null) window.clearTimeout(pending.current)
      pending.current = window.setTimeout(() => {
        pending.current = null
        refetch()
      }, 150)
    }
    const handlers = EVENT_TYPES.map((type) => {
      const handler = (e: MessageEvent) => {
        let parsed: SwarmEvent
        try {
          parsed = JSON.parse(e.data)
        } catch {
          return
        }
        setEvents((prev) => (prev.some((p) => p.seq === parsed.seq) ? prev : [...prev, parsed]))
        schedule()
        if (type === "audit_checkpoint") {
          es.close()
          setStreaming(false)
        }
      }
      es.addEventListener(type, handler as EventListener)
      return [type, handler] as const
    })

    return () => {
      handlers.forEach(([type, handler]) => es.removeEventListener(type, handler as EventListener))
      es.close()
      setStreaming(false)
      if (pending.current !== null) window.clearTimeout(pending.current)
    }
  }, [id, refetch])

  const answer = useCallback(
    async (requestId: string, decision: "approve" | "deny") => {
      try {
        await api.answer(requestId, decision, reviewer)
        await refetch()
      } catch (e) {
        reportError(e, decision === "approve" ? "Approval refused" : "Denial refused")
      }
    },
    [refetch, reviewer],
  )

  return { investigation, agents, events, streaming, isMock: false, answer }
}

export function useInvestigation(id: string | undefined, reviewer: string): Live {
  const isMock = id === MOCK_ID
  const mock = useMockDriver(isMock)
  const live = useLive(isMock ? undefined : id, reviewer)
  return isMock ? mock : live
}
