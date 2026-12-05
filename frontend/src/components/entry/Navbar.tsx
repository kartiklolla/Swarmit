import { Link } from "react-router-dom"
import { motion } from "motion/react"
import { Logo } from "@/components/Logo"
import { cn } from "@/lib/utils"

export function Navbar({ llm }: { llm: boolean | null }) {
  return (
    <motion.nav
      initial={{ y: -22, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
      transition={{ duration: 0.5, ease: [0.22, 1, 0.36, 1] }}
      className="fixed inset-x-0 top-5 z-50 flex justify-center px-6"
    >
      <div className="flex w-full max-w-5xl items-center gap-4 rounded-full bg-panel/85 py-2 pr-2 pl-6 shadow-[0_1px_2px_rgba(20,18,12,.05),0_14px_38px_-18px_rgba(20,18,12,.28)] ring-1 ring-black/5 backdrop-blur-xl">
        <Link to="/" className="text-[1.0625rem] text-foreground">
          <Logo />
        </Link>
        <div className="ml-auto flex items-center gap-1">
          <span className="rounded-full bg-primary px-5 py-2 text-[0.8125rem] font-medium text-primary-foreground">
            Investigate
          </span>
          <Link
            to="/bazaar"
            className="rounded-full px-5 py-2 text-[0.8125rem] font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
          >
            AgentBazaar
          </Link>
          <span
            className={cn(
              "ml-2 inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[0.6875rem] font-medium tracking-tight",
              llm
                ? "border-brand/25 bg-brand/8 text-brand"
                : "border-border bg-muted/60 text-muted-foreground",
            )}
            title={llm === null ? "Checking the API" : llm ? "An LLM is available: live, or recorded answers to replay" : "No LLM available; the planner falls back to rules"}
          >
            <span
              className={cn(
                "size-1.5 rounded-full",
                llm ? "bg-brand" : "bg-muted-foreground/60",
              )}
            />
            LLM {llm === null ? "…" : llm ? "on" : "off"}
          </span>
        </div>
      </div>
    </motion.nav>
  )
}
