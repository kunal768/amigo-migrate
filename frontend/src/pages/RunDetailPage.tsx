import { useEffect } from "react"
import { Link, useParams } from "react-router"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ChevronRight, RotateCw } from "lucide-react"
import { toast } from "sonner"
import { api, ApiError, chunksQuery } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Gate } from "@/components/Gate"
import type { Run, RunEvent } from "@/lib/types"
import { useRunEvents } from "@/lib/sse"
import { liveUsage } from "@/lib/usage"
import { useMe } from "@/components/AppShell"
import { ConfigHash, PolicyBadge, StateBadge } from "@/components/run/badges"
import { FailureBanner } from "@/components/run/FailureBanner"
import { Timeline } from "@/components/run/Timeline"
import { ChunkPanel } from "@/components/run/ChunkPanel"
import { ChecksPanel } from "@/components/run/ChecksPanel"
import { ModelPanel } from "@/components/run/ModelPanel"
import { TransformView } from "@/components/run/TransformView"
import { ApprovalPanel } from "@/components/run/ApprovalPanel"
import { Pipeline } from "@/components/run/Pipeline"
import { Skeleton } from "@/components/ui/skeleton"
import { exactTime, relativeTime, num, usd, duration } from "@/lib/format"

function ResumeBar({ run, canResume }: { run: Run; canResume: boolean }) {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: () => api.post(`/runs/${run.id}/resume`),
    onSuccess: () => { toast.success("Resuming: finished chunks are skipped"); qc.invalidateQueries({ queryKey: ["run", run.id] }) },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Couldn't resume"),
  })
  return (
    <div role="status" data-testid="interrupted" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn/40 border-l-4 border-l-warn bg-warn/[0.07] px-3 py-2">
      <p className="text-[13px]"><span className="font-medium">This run was interrupted</span> in {run.state.toLowerCase().replaceAll("_", " ")}. Resuming skips finished chunks; nothing is copied twice.</p>
      <Gate reason={canResume ? null : "Resuming needs the operator role."}>
        <Button size="sm" disabled={!canResume || m.isPending} onClick={() => m.mutate()}><RotateCw /> Resume</Button>
      </Gate>
    </div>
  )
}

/** The table of the most recent failed check, so the transform opens where the problem is. */
function failedTable(events: RunEvent[]): string | undefined {
  const last = [...events].reverse().find((e) => e.type === "checks_failed")
  const name = (last?.payload.checks as string[] | undefined)?.find((c) => c.includes(".") && !c.startsWith("invariant.") && !c.startsWith("constraint."))
  return name?.split(".")[0]
}

export function RunDetailPage() {
  const { id = "" } = useParams()
  const qc = useQueryClient()
  const { data: me } = useMe()
  const run = useQuery({ queryKey: ["run", id], queryFn: () => api.get<Run>(`/runs/${id}`), refetchInterval: 5000 })
  useQuery(chunksQuery(id)) // starts the ledger fetch alongside the run's, not after the panels mount
  const { events, status } = useRunEvents(id)

  // A state change in the stream refreshes the run, its report and its chunks.
  const states = events.filter((e) => e.type === "state").length
  useEffect(() => {
    if (states) {
      qc.invalidateQueries({ queryKey: ["run", id] })
      qc.invalidateQueries({ queryKey: ["chunks", id] })
    }
  }, [states, id, qc])

  if (run.isLoading) return <div className="space-y-3 p-6"><Skeleton className="h-8 w-80" /><Skeleton className="h-64" /></div>
  if (run.isError || !run.data) return <p className="p-6 text-bad">Couldn't load run {id}.</p>
  const r = run.data
  const usage = liveUsage(r, events)

  return (
    <>
      <div className="mx-auto w-full max-w-[1600px] flex-1 space-y-4 px-4 pt-4 pb-[calc(var(--approval-bar-h,0px)+1rem)]">
        <nav aria-label="Breadcrumb" className="flex items-center gap-1 text-[12px] text-muted-foreground">
          <Link to="/" className="hover:text-foreground">Runs</Link>
          <ChevronRight className="size-3" aria-hidden />
          <span className="font-mono text-foreground">{r.id}</span>
        </nav>
        <header className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="mr-1 text-lg font-semibold tracking-tight">{r.config_name ?? "Run"}</h1>
            <StateBadge state={r.state} />
            <PolicyBadge policy={r.policy} />
            {r.dry_run ? <span className="inline-flex h-6 items-center rounded-md border border-border px-2 text-xs text-muted-foreground">Dry run</span> : null}
            {r.sabotage ? <span data-testid="sabotage-badge" title="Demo: the stub model submits planted bug 1 on attempt 1" className="inline-flex h-6 items-center rounded-md border border-warn/40 bg-warn/10 px-2 text-xs text-warn">Sabotage demo</span> : null}
            <ConfigHash hash={r.config_hash} />
          </div>
          <Pipeline run={r} events={events} />
          <p className="text-[12px] text-muted-foreground">
            Started by <span className="text-foreground">{r.started_by ?? "–"}</span>{" "}
            <time dateTime={r.created_at} title={exactTime(r.created_at)}>{relativeTime(r.created_at)}</time>
            {" · "}attempt {r.attempt} of {r.max_attempts} · <span data-testid="run-tokens">{num(usage.tokens)} tokens</span> · {usd(usage.cost)} · {duration(r.wall_seconds)}
          </p>
          {r.interrupted && <ResumeBar run={r} canResume={!!me?.roles.includes("operator")} />}
        </header>

        <FailureBanner run={r} />

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[300px_minmax(0,1fr)_360px]">
          <aside className="order-last flex max-h-[calc(100dvh-14rem)] min-h-64 flex-col rounded-lg border border-border bg-card lg:order-first lg:sticky lg:top-16">
            <Timeline events={events} status={status} />
          </aside>
          <div className="min-w-0 space-y-4">
            <ChunkPanel run={r} events={events} />
            <TransformView events={events} finished={["FAILED", "REJECTED"].includes(r.state)} focusTable={failedTable(events)} />
          </div>
          <div className="min-w-0 space-y-4">
            <ChecksPanel run={r} />
            <ModelPanel run={r} events={events} />
          </div>
        </div>
      </div>
      {me && <ApprovalPanel run={r} me={me} />}
    </>
  )
}
