export function Marquee({ items, onPick }: { items: string[]; onPick: (v: string) => void }) {
  if (!items.length) return null
  const loop = [...items, ...items]
  return (
    <div className="marquee relative overflow-hidden border-t border-border bg-panel py-5">
      <div className="marquee-track flex w-max items-center gap-10 pr-10">
        {loop.map((text, i) => (
          <button
            key={`${i}-${text.slice(0, 12)}`}
            type="button"
            onClick={() => onPick(text)}
            className="group flex shrink-0 items-center gap-3 text-left"
          >
            <span className="size-1.5 shrink-0 rounded-full bg-brand" aria-hidden />
            <span className="max-w-[46ch] truncate text-[0.9375rem] font-medium tracking-tight text-foreground/80 transition-colors group-hover:text-brand">
              {text}
            </span>
          </button>
        ))}
      </div>
      <div className="pointer-events-none absolute inset-y-0 left-0 w-24 bg-gradient-to-r from-panel to-transparent" />
      <div className="pointer-events-none absolute inset-y-0 right-0 w-24 bg-gradient-to-l from-panel to-transparent" />
    </div>
  )
}
