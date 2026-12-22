import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { api, chunksQuery } from "@/lib/api"
import type { ChunkRow, EngineRunChunks, Revealed, Run, RunEvent } from "@/lib/types"
import { useMe } from "@/components/AppShell"
import { ChunkGrid, type ChunkGridHandle, type GridChunk } from "@/components/grid/ChunkGrid"
import { STATUS, summarize, type Counts, type StatusCode } from "@/components/grid/grid"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { FailureDetails } from "./Samples"
import { keyRange, num } from "@/lib/format"
import { cn } from "@/lib/utils"
import { Skeleton } from "@/components/ui/skeleton"

const code = (s: string): StatusCode => (STATUS as Record<string, StatusCode>)[s] ?? STATUS.pending

function label(r: EngineRunChunks, i: number, samples: number) {
  return r.mode === "full" ? "Full load" : samples > 1 ? `Sample ${i + 1}` : "Sample"
}

export function ChunkPanel({ run, events }: { run: Run; events: RunEvent[] }) {
  const { data: me } = useMe()
  const qc = useQueryClient()
  const { data, isLoading } = useQuery(chunksQuery(run.id))
  const runs = data ?? []
  const [selected, setSelected] = useState<string | null>(null)
  const current = runs.find((r) => r.engine_run_id === selected) ?? runs[runs.length - 1]
  const handles = useRef<Record<string, ChunkGridHandle | null>>({})
  const [counts, setCounts] = useState<Record<string, Counts>>({})
  const [open, setOpen] = useState<GridChunk | null>(null)
  const applied = useRef(0)
  const rate = useRef<{ t: number; done: number }[]>([])

  // A new engine run (or a run whose chunks we haven't fetched): fetch the ledger again.
  const known = useMemo(() => new Set(runs.map((r) => r.engine_run_id)), [runs])
  useEffect(() => {
    const unknown = events.some((e) => e.type === "chunks" && !known.has(e.payload.engine_run_id))
    if (unknown) qc.invalidateQueries({ queryKey: ["chunks", run.id] })
  }, [events, known, qc, run.id])

  // Live updates: apply every new batched `chunks` event to the visible grid.
  useEffect(() => {
    for (let i = applied.current; i < events.length; i++) {
      const e = events[i]
      if (e.type !== "chunks" || e.payload.engine_run_id !== current?.engine_run_id) continue
      const updates = (e.payload.updates as { table: string; seq: number; status: string }[]).map((u) => ({
        table: u.table, seq: u.seq, status: code(u.status),
      }))
      for (const h of Object.values(handles.current)) h?.apply(updates)
    }
    applied.current = events.length
  }, [events, current?.engine_run_id])

  // When the selection changes, re-apply every event for it on top of the fetched snapshot.
  useEffect(() => { applied.current = 0 }, [current?.engine_run_id])

  // Test hook (benchmarks): only present when a test page asks for it.
  useEffect(() => {
    const w = window as unknown as { __AMIGO_TEST__?: boolean; __amigoGrid?: unknown }
    if (w.__AMIGO_TEST__) {
      w.__amigoGrid = (updates: { table: string; seq: number; status: string }[]) => {
        const u = updates.map((x) => ({ table: x.table, seq: x.seq, status: code(x.status) }))
        for (const h of Object.values(handles.current)) h?.apply(u)
      }
    }
  }, [])

  const onCounts = useCallback((table: string, c: Counts) => {
    setCounts((prev) => ({ ...prev, [table]: c }))
  }, [])

  const tables = useMemo(() => {
    const by = new Map<string, ChunkRow[]>()
    for (const c of current?.chunks ?? []) {
      const rows = by.get(c.table_name)
      if (rows) rows.push(c)
      else by.set(c.table_name, [c])
    }
    return [...by.entries()].map(([table, rows]) => {
      rows.sort((a, b) => a.seq - b.seq)
      return { table, rows, chunks: rows.map((r) => ({ table, seq: r.seq, lo: r.lo, hi: r.hi })), initial: rows.map((r) => code(r.status)) }
    })
  }, [current])

  const total = Object.values(counts).reduce(
    (a, c) => ({ total: a.total + c.total, pending: a.pending + c.pending, running: a.running + c.running, done: a.done + c.done, failed: a.failed + c.failed, error: a.error + c.error }),
    { total: 0, pending: 0, running: 0, done: 0, failed: 0, error: 0 },
  )

  // Throughput: chunks finished over the last ~10 s, and rows/s from the average chunk size.
  const now = performance.now()
  rate.current = [...rate.current.filter((p) => now - p.t < 10_000), { t: now, done: total.done + total.failed + total.error }]
  const first = rate.current[0]
  const finished = total.done + total.failed + total.error
  const perSec = rate.current.length > 1 && now - first.t > 1500 ? ((finished - first.done) * 1000) / (now - first.t) : 0
  const avgRows = useMemo(() => {
    const done = (current?.chunks ?? []).filter((c) => c.source_rows != null)
    return done.length ? done.reduce((a, c) => a + (c.source_rows ?? 0), 0) / done.length : null
  }, [current])
  const remaining = total.pending + total.running
  const live = remaining > 0 && perSec > 0

  // Screen readers: the summary is announced at most every 3 s.
  const summary = total.total ? summarize(total) : ""
  const [spoken, setSpoken] = useState("")
  const lastSpoken = useRef(0)
  useEffect(() => {
    const t = performance.now()
    if (summary && t - lastSpoken.current > 3000) {
      lastSpoken.current = t
      setSpoken(summary)
    }
  }, [summary])

  const openRow = open ? tables.find((t) => t.table === open.table)?.rows.find((r) => r.seq === open.seq) : undefined
  const sensitive = open ? run.sensitive_columns[open.table] ?? [] : []

  return (
    <section aria-labelledby="chunks-h" className="rounded-lg border border-border bg-card">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
        <div className="flex items-center gap-3">
          <h2 id="chunks-h" className="font-semibold">Chunks</h2>
          {runs.length > 1 && (
            <div role="tablist" aria-label="Engine runs" className="flex gap-1">
              {runs.map((r) => (
                <button key={r.engine_run_id} role="tab" aria-selected={r === current}
                  onClick={() => setSelected(r.engine_run_id)}
                  className={cn("h-6 rounded-md px-2 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring", r === current ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:bg-muted")}>
                  {label(r, runs.filter((x) => x.mode === "sample").indexOf(r), runs.filter((x) => x.mode === "sample").length)}
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="flex items-center gap-4 font-mono text-[12px] text-muted-foreground tabular-nums">
          {live && <span>{num(Math.round(perSec * (avgRows ?? 0)))} rows/s</span>}
          {live && <span>~{Math.ceil(remaining / perSec)} s left</span>}
          <span data-testid="chunk-summary" className="text-foreground">{summary}</span>
        </div>
      </header>
      <div className="sr-only" aria-live="polite" aria-atomic="true" data-testid="chunk-summary-live">{spoken}</div>

      <div className="space-y-3 p-4">
        {isLoading && <Skeleton className="h-24 w-full" />}
        {!isLoading && !current && (
          <p className="text-muted-foreground">
            {run.state === "FAILED" ? "No chunks: the run stopped before any data moved." : "No chunks yet: the sample run starts after the model submits its transforms."}
          </p>
        )}
        {current && (
          <p className="text-[12px] text-muted-foreground">
            {current.mode === "full" ? "Full load into app_next in the target" : "Sample run in staging"} · <span className="font-mono">{current.engine_run_id}</span>
          </p>
        )}
        {tables.map((t) => (
          <div key={`${current?.engine_run_id}-${t.table}`} className="space-y-1.5">
            <div className="flex items-baseline justify-between">
              <h3 className="font-mono text-[12px] text-muted-foreground">{t.table}</h3>
              <span className="font-mono text-[11px] text-muted-foreground tabular-nums">{counts[t.table] ? summarize(counts[t.table]) : ""}</span>
            </div>
            <div className="max-h-80 overflow-y-auto">
              <ChunkGrid table={t.table} chunks={t.chunks} initial={t.initial} onOpen={setOpen} onCounts={onCounts}
                handle={(h) => { handles.current[t.table] = h }} />
            </div>
          </div>
        ))}
        {current && <Legend />}
      </div>

      <Dialog open={!!open} onOpenChange={(o) => !o && setOpen(null)}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl" data-testid="chunk-dialog">
          <DialogHeader>
            <DialogTitle className="font-mono text-sm">{open?.table} · chunk {open ? open.seq + 1 : ""}</DialogTitle>
            <DialogDescription>Keys {keyRange(open)} · {openRow?.status ?? "pending"}{openRow?.worker ? ` · worker ${openRow.worker}` : ""}</DialogDescription>
          </DialogHeader>
          {openRow && (
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 font-mono text-[12px]">
              <dt className="text-muted-foreground">source rows</dt><dd>{num(openRow.source_rows)}</dd>
              <dt className="text-muted-foreground">loaded</dt><dd>{num(openRow.loaded_rows)}</dd>
              <dt className="text-muted-foreground">quarantined</dt><dd>{num(openRow.rejected_rows)}</dd>
              <dt className="text-muted-foreground">source hash</dt><dd className="truncate">{openRow.source_hash ?? "–"}</dd>
              <dt className="text-muted-foreground">target hash</dt><dd className="truncate">{openRow.target_hash ?? "–"}</dd>
            </dl>
          )}
          {openRow?.error && <p className="rounded-md bg-bad-soft p-2 font-mono text-[12px] text-bad">{openRow.error}</p>}
          {openRow?.failure && Object.entries(openRow.failure).map(([name, f]) => (
            <FailureDetails key={name} name={name} f={f} sensitive={sensitive}
              reveal={me?.can_reveal && current ? (key) => api.post<Revealed>(`/runs/${run.id}/reveal`, { engine_run_id: current.engine_run_id, seq: openRow.seq, check: name, key }) : undefined} />
          ))}
        </DialogContent>
      </Dialog>
    </section>
  )
}

function Legend() {
  const items = [
    ["Pending", "bg-[var(--cell-pending)]"],
    ["Running", "swatch-running"],
    ["Done", "bg-[var(--cell-done)]"],
    ["Failed check", "swatch-failed"],
    ["SQL error", "swatch-error"],
  ]
  return (
    <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted-foreground">
      {items.map(([name, cls]) => (
        <li key={name} className="flex items-center gap-1.5">
          <span className={cn("inline-block size-3 rounded-[2px]", cls)} aria-hidden />
          {name}
        </li>
      ))}
      <li className="ml-auto hidden sm:block">Keys: arrows · F next failed · Enter details</li>
    </ul>
  )
}
