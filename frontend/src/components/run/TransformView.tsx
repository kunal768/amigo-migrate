import { useEffect, useMemo, useState } from "react"
import type { RunEvent } from "@/lib/types"
import { cn } from "@/lib/utils"

export function TransformView({ events, finished = false }: { events: RunEvent[]; finished?: boolean }) {
  const attempts = useMemo(
    () => events.filter((e) => e.type === "attempt_finished" && e.payload.transforms).map((e) => ({ n: e.attempt, sql: e.payload.transforms as Record<string, string> })),
    [events],
  )
  const [attempt, setAttempt] = useState<number | null>(null)
  const current = attempts.find((a) => a.n === attempt) ?? attempts[attempts.length - 1]
  const tables = current ? Object.keys(current.sql) : []
  const [table, setTable] = useState<string | null>(null)
  const t = table && tables.includes(table) ? table : tables[0]
  const code = current && t ? current.sql[t].trim() : ""
  const [html, setHtml] = useState("")
  useEffect(() => {
    let alive = true
    if (code) import("@/lib/highlight").then((m) => m.sqlToHtml(code)).then((h) => alive && setHtml(h))  // Shiki loads on demand
    return () => { alive = false }
  }, [code])

  return (
    <section aria-labelledby="sql-h" className="rounded-lg border border-border bg-card">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
        <h2 id="sql-h" className="font-semibold">Transform</h2>
        <div className="flex flex-wrap gap-3">
          {attempts.length > 0 && (
            <div role="tablist" aria-label="Attempt" className="flex gap-1">
              {attempts.map((a) => (
                <button key={a.n} role="tab" aria-selected={a === current} onClick={() => setAttempt(a.n)}
                  className={cn("h-6 rounded-md px-2 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", a === current ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:bg-muted")}>
                  Attempt {a.n}
                </button>
              ))}
            </div>
          )}
          {tables.length > 0 && (
            <div role="tablist" aria-label="Table" className="flex gap-1">
              {tables.map((name) => (
                <button key={name} role="tab" aria-selected={name === t} onClick={() => setTable(name)}
                  className={cn("h-6 rounded-md px-2 font-mono text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", name === t ? "bg-muted text-foreground" : "text-muted-foreground hover:bg-muted")}>
                  {name}
                </button>
              ))}
            </div>
          )}
        </div>
      </header>
      {!current && <p className="p-4 text-muted-foreground">{finished ? "No transform: the model never submitted a usable one." : "No transform yet: the model hasn't submitted one."}</p>}
      {current && (
        <div className="max-h-[420px] overflow-auto px-4 py-3 font-mono text-[12px] leading-5 [&_pre]:whitespace-pre"
             data-testid="transform-sql"
             dangerouslySetInnerHTML={html ? { __html: html } : undefined}>
          {html ? undefined : <pre>{code}</pre>}
        </div>
      )}
    </section>
  )
}
