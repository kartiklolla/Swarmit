import { useEffect, useState } from "react"
import { motion } from "motion/react"

function useCountUp(to: number, duration = 1100, delay = 0) {
  const [value, setValue] = useState(0)
  useEffect(() => {
    let raf = 0
    let start = 0
    const run = (t: number) => {
      if (!start) start = t
      const p = Math.min(1, (t - start) / duration)
      const eased = 1 - Math.pow(1 - p, 3)
      setValue(Math.round(to * eased))
      if (p < 1) raf = requestAnimationFrame(run)
    }
    const timer = window.setTimeout(() => {
      raf = requestAnimationFrame(run)
    }, delay)
    return () => {
      window.clearTimeout(timer)
      cancelAnimationFrame(raf)
    }
  }, [to, duration, delay])
  return value
}

function Stat({ value, label, delay }: { value: number; label: string; delay: number }) {
  const shown = useCountUp(value, 1100, delay)
  return (
    <div className="flex flex-col gap-1.5 pr-7 pl-0 first:pl-0">
      <span className="display text-[2.25rem] leading-none">{shown}</span>
      <span className="text-[0.8125rem] text-muted-foreground">{label}</span>
    </div>
  )
}

export function Stats({ agents, levels, incidents }: { agents: number; levels: number; incidents: number }) {
  const items = [
    { value: agents, label: "agents in the bazaar" },
    { value: levels, label: "levels per agent" },
    { value: incidents, label: "incidents investigated" },
  ]
  return (
    <motion.div
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5, delay: 0.72, ease: [0.22, 1, 0.36, 1] }}
      className="flex items-stretch"
    >
      {items.map((item, i) => (
        <div
          key={item.label}
          className="flex items-stretch"
        >
          {i > 0 && <div className="mr-7 w-px bg-border" />}
          <Stat value={item.value} label={item.label} delay={820 + i * 110} />
        </div>
      ))}
    </motion.div>
  )
}
