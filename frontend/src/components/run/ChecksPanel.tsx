import { useMemo, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { CheckCircle2, ChevronRight, XCircle } from "lucide-react"
import { api, chunksQuery } from "@/lib/api"
import type { CheckResult, EngineRunChunks, Failure, Report, Revealed, Run } from "@/lib/types"
import { useMe } from "@/components/AppShell"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { FailureDetails } from "./Samples"
import { num } from "@/lib/format"
import { Skeleton } from "@/components/ui/skeleton"

interface Row {
  name: string
  passed: boolean
  source?: unknown
  target?: unknown
  detail?: string
  table: string | null
  failures: Failure[]
}

function fromReport(r: Report): Row[] {
  return r.checks.map((c: CheckResult) => ({
    name: c.name, passed: c.passed, table: c.table, failures: c.failures,
    source: c.source_value, target: c.target_value,
    detail: c.chunks_checked != null ? `${num(c.chunks_checked - (c.chunks_failed ?? 0))} of ${num(c.chunks_checked)} chunks` : c.kind,
  }))
}

/** Without a final report: the first failing chunk of the latest engine run. */
function fromChunks(runs: EngineRunChunks[]): { rows: Row[]; scope: string } | null {
  const latest = runs[runs.length - 1]
  if (!latest) return null
  const failed = latest.chunks.filter((c) => c.status === "failed" || c.status === "error").sort((a, b) => a.seq - b.seq)
  const rows: Row[] = []
  for (const c of failed.slice(0, 1)) {
    if (c.error) rows.push({ name: "sql_error", passed: false, table: c.table_name, failures: [{ key_range: { lo: c.lo, hi: c.hi }, message: c.error }] })
    for (const [name, f] of Object.entries(c.failure ?? {}).sort()) rows.push({ name, passed: false, table: c.table_name, failures: [f], detail: `chunk ${c.seq + 1}` })
  }
  const done = latest.chunks.filter((c) => c.status === "done").length
  return { rows, scope: `${latest.mode === "full" ? "Full load" : "Sample run"}: ${done} of ${latest.chunks.length} chunks passed every check${failed.length ? "; first failing chunk shown" : ""}` }
}

export function ChecksPanel({ run }: { run: Run }) {
  const { data: me } = useMe()
  const report = useQuery({
    queryKey: ["report", run.id, run.state],
    queryFn: () => api.get<{ report: Report | null }>(`/runs/${run.id}/report`),
  })
  const chunks = useQuery(chunksQuery(run.id))
  const [open, setOpen] = useState<Row | null>(null)
  const view = useMemo(() => {
    if (report.data?.report) {
      const r = report.data.report
      return { rows: fromReport(r), scope: `Final check: ${r.checks_passed} of ${r.checks_total} passed` }
    }
    return chunks.data ? fromChunks(chunks.data) : null
  }, [report.data, chunks.data])

  return (
    <section aria-labelledby="checks-h" className="rounded-lg border border-border bg-card">
      <header className="border-b border-border px-4 py-2.5">
        <h2 id="checks-h" className="font-semibold">Checks</h2>
        {view && <p className="text-[12px] text-muted-foreground">{view.scope}</p>}
      </header>
      {(report.isLoading || chunks.isLoading) && <div className="p-4"><Skeleton className="h-20" /></div>}
      {!report.isLoading && !chunks.isLoading && (!view || view.rows.length === 0) && (
        <p className="p-4 text-muted-foreground">
          {run.state === "FAILED" && !(chunks.data ?? []).length ? "No checks ran: the model never submitted a usable transform." : "No failed checks so far."}
        </p>
      )}
      <ul className="divide-y divide-border" data-testid="checks">
        {view?.rows.map((r, i) => (
          <li key={`${r.name}-${i}`}>
            <button
              type="button"
              disabled={r.passed}
              onClick={() => setOpen(r)}
              className="grid w-full grid-cols-[auto_1fr_auto] items-center gap-2 px-4 py-2 text-left outline-none enabled:hover:bg-muted/60 focus-visible:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
            >
              {r.passed ? <CheckCircle2 className="size-4 text-ok" aria-label="passed" /> : <XCircle className="size-4 text-bad" aria-label="failed" />}
              <span className="min-w-0">
                <span className="block truncate font-mono text-[12px]">{r.name}</span>
                {(r.detail || r.source != null) && (
                  <span className="block truncate font-mono text-[11px] text-muted-foreground">
                    {r.detail}{r.source != null && r.target != null && typeof r.source !== "object" ? ` · ${String(r.source)} → ${String(r.target)}` : ""}
                  </span>
                )}
              </span>
              {!r.passed && <ChevronRight className="size-4 text-muted-foreground" aria-hidden />}
            </button>
          </li>
        ))}
      </ul>
      <Dialog open={!!open} onOpenChange={(o) => !o && setOpen(null)}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl" data-testid="check-dialog">
          <DialogHeader>
            <DialogTitle className="font-mono text-sm">{open?.name}</DialogTitle>
            <DialogDescription>Where it failed, with sample rows from both sides. Values of sensitive columns are described, never shown.</DialogDescription>
          </DialogHeader>
          {open?.failures.map((f, i) => (
            <FailureDetails key={i} name={open.name} f={f} sensitive={open.table ? run.sensitive_columns[open.table] ?? [] : []}
              reveal={me?.can_reveal ? (key) => api.post<Revealed>(`/runs/${run.id}/reveal`, { check: open.name, key }) : undefined} />
          ))}
        </DialogContent>
      </Dialog>
    </section>
  )
}
