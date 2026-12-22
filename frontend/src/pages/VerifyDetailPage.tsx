import { useEffect, useRef, useState } from "react"
import { Link, useParams } from "react-router"
import { useQuery } from "@tanstack/react-query"
import { CheckCircle2, ChevronLeft, XCircle } from "lucide-react"
import { api } from "@/lib/api"
import { exactTime, keyRange, num, relativeTime } from "@/lib/format"
import type { CheckResult, Revealed } from "@/lib/types"
import { useMe } from "@/components/AppShell"
import { changed, code, isFinal, type Verification, type VerifyChunk } from "@/lib/verify"
import { ChunkGrid, type ChunkGridHandle, type GridChunk } from "@/components/grid/ChunkGrid"
import { FailureDetails } from "@/components/run/Samples"
import { VerifyBadge } from "@/components/VerifyBadge"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"

export function VerifyDetailPage() {
  const { id = "" } = useParams()
  const q = useQuery({
    queryKey: ["verification", id],
    queryFn: () => api.get<Verification>(`/verifications/${id}`),
    refetchInterval: (query) => (query.state.data && isFinal(query.state.data.state) ? false : 1000),
  })
  const v = q.data
  return (
    <div className="mx-auto w-full max-w-[1600px] space-y-4 px-4 py-4">
      <Link to="/verify" className="inline-flex items-center gap-1 text-[12px] text-muted-foreground outline-none hover:text-foreground focus-visible:underline"><ChevronLeft className="size-3.5" /> Verify</Link>
      {q.isLoading && <Skeleton className="h-40" />}
      {q.isError && <p role="alert" className="text-bad">This verification couldn't be loaded.</p>}
      {v && (
        <>
          <header className="flex flex-wrap items-center gap-3">
            <h1 className="font-mono text-lg font-semibold">{v.id}</h1>
            <VerifyBadge state={v.state} interrupted={v.interrupted} />
          </header>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[13px] sm:grid-cols-[auto_1fr_auto_1fr]">
            <dt className="text-muted-foreground">Config</dt><dd>{v.config}</dd>
            <dt className="text-muted-foreground">Target</dt><dd className="font-mono text-[12px]">{v.db}.{v.target_schema}</dd>
            <dt className="text-muted-foreground">Quarantine</dt><dd className="font-mono text-[12px]">{v.quarantine_table ? `${v.quarantine_table}${v.quarantine_run_id ? ` (run ${v.quarantine_run_id})` : ""}` : "none"}</dd>
            <dt className="text-muted-foreground">Started</dt><dd title={exactTime(v.created_at)}>{relativeTime(v.created_at)} by {v.started_by}</dd>
          </dl>
          {v.error && <p role="alert" className="rounded-md border border-warn/30 border-l-4 border-l-warn bg-warn/[0.06] p-3 text-[13px]" data-testid="verify-error">{v.error}</p>}
          <Grids v={v} />
          {v.report && <Checks v={v} />}
        </>
      )}
    </div>
  )
}

function Grids({ v }: { v: Verification }) {
  const tables = v.tables ?? []
  const handles = useRef<Record<string, ChunkGridHandle | null>>({})
  const last = useRef<Record<string, VerifyChunk[]>>({})
  const [open, setOpen] = useState<GridChunk | null>(null)
  useEffect(() => {
    for (const t of tables) {
      if (last.current[t.table]) handles.current[t.table]?.apply(changed(last.current[t.table], t.chunks, t.table))
      last.current[t.table] = t.chunks
    }
  }, [tables])
  if (!tables.length) {
    return v.state === "ERROR" ? null : <p className="text-muted-foreground">Planning the chunks…</p>
  }
  const detail = open ? tables.find((t) => t.table === open.table)?.chunks[open.seq] : null
  return (
    <section aria-labelledby="chunks-h" className="space-y-3 rounded-lg border border-border bg-card p-4">
      <h2 id="chunks-h" className="font-semibold">Chunks</h2>
      {tables.map((t) => {
        const done = t.chunks.filter((c) => c.status !== "pending").length
        const failed = t.chunks.filter((c) => c.status === "failed").length
        return (
          <div key={t.table} className="space-y-1.5">
            <div className="flex items-baseline justify-between">
              <h3 className="font-mono text-[12px] text-muted-foreground">{t.table}</h3>
              <span className="font-mono text-[11px] text-muted-foreground tabular-nums">{num(done)} of {num(t.chunks.length)} checked{failed ? `, ${num(failed)} failed` : ""}</span>
            </div>
            <div className="max-h-80 overflow-y-auto">
              <ChunkGrid table={t.table} chunks={t.chunks.map((c) => ({ table: t.table, seq: c.seq, lo: c.lo, hi: c.hi }))}
                initial={t.chunks.map((c) => code(c.status))} onOpen={setOpen}
                handle={(h) => { handles.current[t.table] = h }} />
            </div>
          </div>
        )
      })}
      <Dialog open={!!open} onOpenChange={(o) => !o && setOpen(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="font-mono text-sm">{open?.table} · chunk {open ? open.seq + 1 : ""}</DialogTitle>
            <DialogDescription>Keys {keyRange(open)}</DialogDescription>
          </DialogHeader>
          <p className="text-[13px]">
            {!detail || detail.status === "pending" ? "Not checked yet."
              : detail.failed.length ? `Failed: ${detail.failed.join(", ")}. The report below has the sample rows.` : "Every check passed."}
          </p>
        </DialogContent>
      </Dialog>
    </section>
  )
}

function Checks({ v }: { v: Verification }) {
  const { data: me } = useMe()
  const report = v.report!
  const [open, setOpen] = useState<CheckResult | null>(null)
  return (
    <section aria-labelledby="checks-h" className="rounded-lg border border-border bg-card">
      <header className="border-b border-border px-4 py-2.5">
        <h2 id="checks-h" className="font-semibold">Checks</h2>
        <p className="text-[12px] text-muted-foreground">{report.checks_passed} of {report.checks_total} passed</p>
      </header>
      <ul className="divide-y divide-border" data-testid="verify-checks">
        {report.checks.map((c) => (
          <li key={c.name}>
            <button type="button" disabled={c.passed} onClick={() => setOpen(c)}
              className="grid w-full grid-cols-[auto_1fr_auto] items-center gap-2 px-4 py-2 text-left outline-none enabled:hover:bg-muted/60 focus-visible:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
              {c.passed ? <CheckCircle2 className="size-4 text-ok" aria-label="passed" /> : <XCircle className="size-4 text-bad" aria-label="failed" />}
              <span className="min-w-0"><span className="font-mono text-[12px]">{c.name}</span> <span className="text-muted-foreground">{c.description}</span></span>
              <span className="text-[12px] text-muted-foreground tabular-nums">
                {c.chunks_checked != null ? `${num(c.chunks_checked - (c.chunks_failed ?? 0))} of ${num(c.chunks_checked)} chunks` : c.kind}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <Dialog open={!!open} onOpenChange={(o) => !o && setOpen(null)}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle className="font-mono text-sm">{open?.name}</DialogTitle>
            <DialogDescription>{open?.description}</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            {open?.failures.map((f, i) => (
              <FailureDetails key={i} name={open.name} f={f} sensitive={(open.table && v.sensitive_columns?.[open.table]) || []}
                reveal={me?.can_reveal ? (key) => api.post<Revealed>(`/verifications/${v.id}/reveal`, { check: open.name, key }) : undefined} />
            ))}
            {!!open?.failures_not_shown && <p className="text-[12px] text-muted-foreground">{num(open.failures_not_shown)} more not shown.</p>}
          </div>
        </DialogContent>
      </Dialog>
    </section>
  )
}
