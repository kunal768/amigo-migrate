import { useEffect } from "react"
import { Link, useParams } from "react-router"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { ChevronRight } from "lucide-react"
import { api } from "@/lib/api"
import type { Run, RunEvent } from "@/lib/types"
import { useRunEvents } from "@/lib/sse"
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
  const run = useQuery({ queryKey: ["run", id], queryFn: () => api.get<Run>(`/runs/${id}`) })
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
            <ConfigHash hash={r.config_hash} />
          </div>
          <Pipeline run={r} events={events} />
          <p className="text-[12px] text-muted-foreground">
            Started by <span className="text-foreground">{r.started_by ?? "–"}</span>{" "}
            <time dateTime={r.created_at} title={exactTime(r.created_at)}>{relativeTime(r.created_at)}</time>
            {" · "}attempt {r.attempt} of {r.max_attempts} · {num(r.tokens)} tokens · {usd(r.cost_usd)} · {duration(r.wall_seconds)}
            {r.interrupted && <span className="ml-2 text-warn">· interrupted: an operator can resume it</span>}
          </p>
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
