import { useEffect, useMemo, useRef, useState } from "react"
import { useNavigate, useParams } from "react-router-dom"
import { AnimatePresence } from "motion/react"
import { toast } from "sonner"
import { TopBar } from "@/components/board/TopBar"
import { AnswerBubble } from "@/components/report/AnswerBubble"
import { FlowGraph } from "@/components/report/FlowGraph"
import { QuestionBubble } from "@/components/report/QuestionBubble"
import { Outcome, ReviewActions, type Decision } from "@/components/report/ReviewActions"
import { useInvestigation } from "@/hooks/useInvestigation"
import { api, reportError } from "@/lib/api"
import { MOCK_ID } from "@/mock/demo"

export default function Report() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const [reviewer, setReviewer] = useState("reviewer.raj")
  const [busy, setBusy] = useState<Decision | null>(null)
  const [celebrate, setCelebrate] = useState(false)
  const loadedAt = useRef(new Date())

  const live = useInvestigation(id, reviewer, { instant: id === MOCK_ID })
  const investigation = live.investigation

  useEffect(() => {
    if (id === MOCK_ID) return
    api.info().then(
      (i) => setReviewer(i.demo_users?.reviewer ?? "reviewer.raj"),
      () => undefined,
    )
  }, [id])

  const askedAt = useMemo(() => {
    const created = live.events.find((e) => e.type === "investigation_created")
    const at = created?.payload?.at ?? created?.payload?.created_at
    const parsed = typeof at === "string" ? new Date(at) : null
    return parsed && !Number.isNaN(parsed.getTime()) ? parsed : loadedAt.current
  }, [live.events])

  const insight = investigation?.insight as any
  const hasFinalReview = (investigation?.open_requests ?? []).some((r) => r.kind === "final_review")
  const canDecide = investigation?.state === "IN_REVIEW" && hasFinalReview

  async function decide(decision: Decision, note?: string) {
    if (!id || !investigation) return
    setBusy(decision)
    try {
      const res = await live.review(id, {
        decision,
        by: reviewer,
        note,
        insight_hash: investigation.insight_hash,
      })
      if (decision === "further" && res.child_id) {
        toast.success("Follow-up started")
        window.setTimeout(() => navigate(`/bazaar/${res.child_id}`), 600)
        return
      }
      if (decision === "approve") {
        setCelebrate(true)
        window.setTimeout(() => setCelebrate(false), 700)
      }
    } catch (e) {
      reportError(e, decision === "approve" ? "Could not accept the report" : "Review refused")
    } finally {
      setBusy(null)
    }
  }

  if (!investigation) {
    return (
      <div className="dark min-h-screen bg-background text-foreground">
        <TopBar
          state={null}
          objective=""
          decisionHash={null}
          streaming={false}
          mock={id === MOCK_ID}
          title="Report"
          backTo={id ? `/bazaar/${id}` : "/bazaar"}
        />
        <p className="px-6 py-20 text-center text-[0.875rem] text-muted-foreground">
          Loading the report…
        </p>
      </div>
    )
  }

  if (!insight) {
    return (
      <div className="dark min-h-screen bg-background text-foreground">
        <TopBar
          state={investigation.state}
          objective={investigation.objective}
          decisionHash={investigation.decision_hash}
          streaming={live.streaming}
          mock={id === MOCK_ID}
          title="Report"
          backTo={`/bazaar/${id}`}
        />
        <div className="mx-auto flex max-w-[1080px] flex-col gap-4 px-6 py-20 text-center">
          <p className="text-[0.9375rem]">The swarm is still working.</p>
          <p className="text-[0.8125rem] text-muted-foreground">
            The report appears once the state reaches IN_REVIEW.
          </p>
        </div>
      </div>
    )
  }

  return (
    <div className="dark min-h-screen bg-background text-foreground">
      <TopBar
        state={investigation.state}
        objective={investigation.objective}
        decisionHash={investigation.decision_hash}
        streaming={live.streaming}
        mock={id === MOCK_ID}
        title="Report"
        backTo={`/bazaar/${id}`}
      />

      <main className="mx-auto flex w-full max-w-[1280px] flex-col gap-10 px-6 pt-10 pb-24">
        <div className="mx-auto w-full max-w-[1080px]">
          <QuestionBubble investigation={investigation} askedAt={askedAt} />
        </div>

        <FlowGraph investigation={investigation} events={live.events} />

        <div className="mx-auto flex w-full max-w-[1080px] flex-col gap-7">
          <AnswerBubble insight={insight} celebrate={celebrate} />

          <AnimatePresence mode="wait">
            {canDecide ? (
              <ReviewActions
                key="actions"
                investigation={investigation}
                reviewer={reviewer}
                busy={busy}
                onDecide={decide}
              />
            ) : (
              <Outcome key="outcome" investigation={investigation} by={reviewer} />
            )}
          </AnimatePresence>
        </div>
      </main>
    </div>
  )
}
