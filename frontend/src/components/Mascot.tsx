import { useEffect, useState } from "react"
import { motion } from "motion/react"
import { cn } from "@/lib/utils"

const GRID = [
  "......o......",
  "......#......",
  "....#####....",
  "...#######...",
  "..#########..",
  ".###########.",
  ".##ee###ee##.",
  ".##ee###ee##.",
  ".###########.",
  "o###########o",
  ".###########.",
  ".##d#####d##.",
  "..#########..",
  "..#########..",
  "..##..#..##..",
]

const W = GRID[0].length
const H = GRID.length

const PAINT: Record<string, string> = {
  "#": "var(--mascot-body)",
  o: "var(--mascot-glow)",
  d: "var(--mascot-shade)",
}

const cells = GRID.flatMap((row, y) =>
  [...row].map((ch, x) => ({ ch, x, y })).filter((c) => c.ch !== "." && c.ch !== "e"),
)

const eyes = GRID.flatMap((row, y) =>
  [...row].map((ch, x) => ({ ch, x, y })).filter((c) => c.ch === "e"),
)

interface MascotProps {
  size?: number
  bob?: boolean
  blink?: boolean
  className?: string
  alert?: boolean
}

export function Mascot({ size = 28, bob = true, blink = true, className, alert = false }: MascotProps) {
  const [lids, setLids] = useState(false)

  useEffect(() => {
    if (!blink) return
    let timer: number
    const schedule = () => {
      timer = window.setTimeout(() => {
        setLids(true)
        window.setTimeout(() => setLids(false), 120)
        schedule()
      }, 2600 + Math.random() * 3200)
    }
    schedule()
    return () => window.clearTimeout(timer)
  }, [blink])

  return (
    <motion.span
      className={cn("inline-block leading-none", className)}
      style={
        {
          "--mascot-body": alert ? "var(--state-wait)" : "var(--brand)",
          "--mascot-glow": alert ? "#ffd58a" : "#9fb6ff",
          "--mascot-shade": alert ? "#9c6a10" : "#2d2db8",
          width: (size * W) / H,
          height: size,
        } as React.CSSProperties
      }
      animate={bob ? { y: [0, -2.5, 0] } : undefined}
      transition={bob ? { duration: 2.4, repeat: Infinity, ease: "easeInOut" } : undefined}
    >
      <svg
        viewBox={`0 0 ${W} ${H}`}
        width="100%"
        height="100%"
        shapeRendering="crispEdges"
        aria-hidden
        focusable="false"
      >
        {cells.map((c) => (
          <rect key={`${c.x}-${c.y}`} x={c.x} y={c.y} width={1} height={1} fill={PAINT[c.ch]} />
        ))}
        <g>
          {eyes.map((c) => (
            <rect
              key={`e-${c.x}-${c.y}`}
              x={c.x}
              y={c.y}
              width={1}
              height={1}
              fill={lids ? "var(--mascot-shade)" : "#f2f5ff"}
            />
          ))}
        </g>
      </svg>
    </motion.span>
  )
}
