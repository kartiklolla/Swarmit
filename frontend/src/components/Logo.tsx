import { APP_NAME } from "@/brand"
import { cn } from "@/lib/utils"

export function Logo({ className, dotClassName }: { className?: string; dotClassName?: string }) {
  return (
    <span className={cn("display inline-flex items-baseline tracking-[-0.04em]", className)}>
      {APP_NAME}
      <span className={cn("ml-[0.08em] size-[0.19em] rounded-full bg-brand", dotClassName)} aria-hidden />
    </span>
  )
}
