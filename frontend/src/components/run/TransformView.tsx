import { useEffect, useMemo, useState } from "react"
import { diffLines } from "diff"
import type { RunEvent } from "@/lib/types"
import { cn } from "@/lib/utils"

export function TransformView({ events, finished = false, focusTable }: { events: RunEvent[]; finished?: boolean; focusTable?: string }) {
  const attempts = useMemo(
    () => events.filter((e) => e.type === "attempt_finished" && e.payload.transforms).map((e) => ({ n: e.attempt, sql: e.payload.transforms as Record<string, string> })),
    [events],
  )
  const [attempt, setAttempt] = useState<number | null>(null)
  const current = attempts.find((a) => a.n === attempt) ?? attempts[attempts.length - 1]
  const previous = current ? attempts[attempts.indexOf(current) - 1] : undefined
  const tables = current ? Object.keys(current.sql) : []
  const [table, setTable] = useState<string | null>(null)
  const t = table && tables.includes(table) ? table : focusTable && tables.includes(focusTable) ? focusTable : tables[0]
  const [mode, setMode] = useState<"sql" | "diff">("sql")
  const showDiff = mode === "diff" && !!previous
  const code = current && t ? current.sql[t].trim() : ""
  const [html, setHtml] = useState("")
  useEffect(() => {
    let alive = true
    if (code) import("@/lib/highlight").then((m) => m.sqlToHtml(code)).then((h) => alive && setHtml(h)) // Shiki loads on demand
    return () => { alive = false }
  }, [code])

  const tab = (on: boolean) => cn("h-6 rounded-md px-2 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", on ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:bg-muted")

  return (
    <section aria-labelledby="sql-h" className="rounded-lg border border-border bg-card">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
        <h2 id="sql-h" className="font-semibold">Transform</h2>
        <div className="flex flex-wrap items-center gap-3">
          {attempts.length > 0 && (
            <div role="tablist" aria-label="Attempt" className="flex gap-1">
              {attempts.map((a) => (
                <button key={a.n} role="tab" aria-selected={a === current} onClick={() => setAttempt(a.n)} className={tab(a === current)}>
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
          {previous && (
            <div role="radiogroup" aria-label="View" className="flex gap-1">
              <button role="radio" aria-checked={!showDiff} onClick={() => setMode("sql")} className={tab(!showDiff)}>SQL</button>
              <button role="radio" aria-checked={showDiff} onClick={() => setMode("diff")} className={tab(showDiff)}>Diff vs attempt {previous.n}</button>
            </div>
          )}
        </div>
      </header>
      {!current && <p className="p-4 text-muted-foreground">{finished ? "No transform: the model never submitted a usable one." : "No transform yet: the model hasn't submitted one."}</p>}
      {current && showDiff && t && <Diff before={previous!.sql[t] ?? ""} after={current.sql[t]} />}
      {current && !showDiff && (
        <div className="max-h-[420px] overflow-auto px-4 py-3 font-mono text-[12px] leading-5 [&_pre]:whitespace-pre"
             data-testid="transform-sql" data-table={t}
             dangerouslySetInnerHTML={html ? { __html: html } : undefined}>
          {html ? undefined : <pre>{code}</pre>}
        </div>
      )}
    </section>
  )
}

function Diff({ before, after }: { before: string; after: string }) {
  const parts = diffLines(before.trim() + "\n", after.trim() + "\n")
  return (
    <pre data-testid="transform-diff" className="max-h-[420px] overflow-auto py-3 font-mono text-[12px] leading-5" aria-label="Changes from the previous attempt">
      {parts.flatMap((p, i) =>
        p.value.replace(/\n$/, "").split("\n").map((ln, j) => (
          <div key={`${i}-${j}`} className={cn("px-4", p.added && "bg-ok/12 text-foreground", p.removed && "bg-bad/12 text-foreground", !p.added && !p.removed && "text-muted-foreground")}>
            <span className={cn("mr-3 inline-block w-3 select-none", p.added && "text-ok", p.removed && "text-bad")} aria-hidden>{p.added ? "+" : p.removed ? "−" : " "}</span>
            {p.added && <span className="sr-only">added: </span>}
            {p.removed && <span className="sr-only">removed: </span>}
            {ln}
          </div>
        )),
      )}
    </pre>
  )
}
