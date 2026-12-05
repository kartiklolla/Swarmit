const token = () => /<([A-Z_]+)_[0-9a-f]{6,}>/g

/** Renders `<NAME_ab12cd34>` placeholders as chips; there is no endpoint to reveal them. */
export function Redacted({ text, className }: { text: string | null | undefined; className?: string }) {
  if (!text) return null
  const parts: React.ReactNode[] = []
  let last = 0
  const re = token()
  let m: RegExpExecArray | null
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push(text.slice(last, m.index))
    parts.push(
      <span
        key={`${m.index}-${m[1]}`}
        title="Customer data, redacted by the gateway"
        className="num mx-px inline-flex items-center gap-1 rounded bg-muted px-1.5 py-px align-baseline text-[0.6875em] text-muted-foreground"
      >
        {m[1]} ••••
      </span>,
    )
    last = m.index + m[0].length
  }
  if (last < text.length) parts.push(text.slice(last))
  return <span className={className}>{parts}</span>
}
