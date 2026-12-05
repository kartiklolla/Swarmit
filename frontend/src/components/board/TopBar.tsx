import { Link } from "react-router-dom"
import { Logo } from "@/components/Logo"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { SwarmState } from "@/lib/api"
import { shortHash } from "@/lib/catalog"
import { cn } from "@/lib/utils"

const STATE_COLOR: Record<SwarmState, string> = {
  FORMING: "#8b8b93",
  ACTIVE: "#5b8dff",
  AWAITING_HUMAN: "#e0a533",
  CONSOLIDATING: "#37b7c3",
  IN_REVIEW: "#5b5bff",
  DISSOLVED: "#45b276",
  HALTED: "#e4584a",
}

export function StatePill({ state, pulse }: { state: SwarmState; pulse?: boolean }) {
  const color = STATE_COLOR[state] ?? "#8b8b93"
  return (
    <span
      className="inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[0.6875rem] font-semibold tracking-wide"
      style={{ color, backgroundColor: `color-mix(in srgb, ${color} 14%, transparent)` }}
    >
      <span
        className={cn("size-1.5 rounded-full", pulse && "animate-pulse")}
        style={{ backgroundColor: color }}
      />
      {state.replace(/_/g, " ")}
    </span>
  )
}

interface TopBarProps {
  state: SwarmState | null
  objective: string
  decisionHash: string | null
  streaming: boolean
  mock: boolean
  title?: string
  backTo?: string
  backLabel?: string
}

export function TopBar({
  state, objective, decisionHash, streaming, mock,
  title = "AgentBazaar", backTo, backLabel = "AgentBazaar",
}: TopBarProps) {
  return (
    <header className="flex shrink-0 items-center gap-4 border-b border-border bg-panel px-5 py-3">
      <Link to="/" className="text-[0.875rem] text-foreground" aria-label="Home">
        <Logo />
      </Link>
      <div className="h-5 w-px bg-border" />
      <h1 className="display shrink-0 text-[1.375rem] tracking-[-0.04em]">{title}</h1>
      {backTo && (
        <Link
          to={backTo}
          className="shrink-0 text-[0.8125rem] text-muted-foreground transition-colors hover:text-foreground"
        >
          ← {backLabel}
        </Link>
      )}

      {objective && (
        <Tooltip>
          <TooltipTrigger
            render={
              <p className="min-w-0 flex-1 truncate text-[0.8125rem] text-muted-foreground">
                {objective}
              </p>
            }
          />
          <TooltipContent className="max-w-sm text-pretty">{objective}</TooltipContent>
        </Tooltip>
      )}
      {!objective && <div className="flex-1" />}

      {mock && (
        <span className="num shrink-0 rounded-full bg-muted px-2.5 py-1 text-[0.6875rem] text-muted-foreground">
          mock replay
        </span>
      )}
      {state && <StatePill state={state} pulse={streaming} />}
      {decisionHash && (
        <span
          className="num shrink-0 text-[0.6875rem] text-muted-foreground"
          title={`decision hash ${decisionHash}`}
        >
          {shortHash(decisionHash)}
        </span>
      )}
    </header>
  )
}
