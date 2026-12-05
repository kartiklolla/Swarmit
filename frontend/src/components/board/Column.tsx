import { COLUMN_META, type ColumnId } from "@/lib/board"

interface ColumnProps {
  id: ColumnId
  count: number
  registerRef: (el: HTMLDivElement | null) => void
  children: React.ReactNode
  empty?: React.ReactNode
}

export function Column({ id, count, registerRef, children, empty }: ColumnProps) {
  const meta = COLUMN_META[id]
  return (
    <div ref={registerRef} className="flex min-h-0 min-w-[11.25rem] flex-col overflow-hidden border-r border-border last:border-r-0">
      <div className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-2.5">
        <span className="size-1.5 shrink-0 rounded-full" style={{ backgroundColor: meta.dot }} />
        <span className="flex-1 truncate text-[0.75rem] font-medium tracking-tight">{meta.name}</span>
        <span className="num text-[0.6875rem] text-muted-foreground">{count}</span>
      </div>
      <div className="thin-scrollbar flex flex-1 flex-col gap-2 overflow-y-auto p-2.5">
        {count === 0 ? empty : children}
      </div>
    </div>
  )
}
