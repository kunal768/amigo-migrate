import { Link, useParams } from "react-router"
import { useQuery } from "@tanstack/react-query"
import { ChevronLeft } from "lucide-react"
import { api } from "@/lib/api"
import { duration, exactTime, relativeTime, usd } from "@/lib/format"
import { meanAttempts, passRate, totalTokens, type EvalRun, type EvalTask, type Evaluation } from "@/lib/evals"
import { EvalBadge } from "@/pages/EvalsPage"
import { ScrollRegion } from "@/components/ScrollRegion"
import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"

export function EvalDetailPage() {
  const { id = "" } = useParams()
  const q = useQuery({
    queryKey: ["evaluation", id],
    queryFn: () => api.get<Evaluation>(`/evaluations/${id}`),
    refetchInterval: (query) => (query.state.data?.state === "RUNNING" ? 5000 : false),
  })
  const e = q.data
  const tasks = Array.isArray(e?.tasks) ? e.tasks : []
  return (
    <div className="mx-auto w-full max-w-[1600px] space-y-4 px-4 py-4">
      <Link to="/evals" className="inline-flex items-center gap-1 text-[12px] text-muted-foreground outline-none hover:text-foreground focus-visible:underline"><ChevronLeft className="size-3.5" /> Model evaluations</Link>
      {q.isLoading && <Skeleton className="h-40" />}
      {q.isError && <p role="alert" className="text-bad">This evaluation couldn't be loaded.</p>}
      {e && (
        <>
          <header className="flex flex-wrap items-center gap-3">
            <h1 className="text-lg font-semibold">{e.endpoint}</h1>
            <span className="font-mono text-[12px] text-muted-foreground">{e.model}</span>
            <EvalBadge e={e} />
          </header>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[13px] sm:grid-cols-[auto_1fr_auto_1fr]">
            <dt className="text-muted-foreground">Passed</dt><dd className="tabular-nums" data-testid="eval-pass-rate">{passRate(e.summary)}</dd>
            <dt className="text-muted-foreground">Suite</dt><dd>{e.suite}, {e.mode}, {e.repeat} runs per task</dd>
            <dt className="text-muted-foreground">Cost</dt><dd className="tabular-nums">{usd(e.summary?.cost_usd)}{e.summary?.cost_per_pass_usd != null && `, ${usd(e.summary.cost_per_pass_usd)} per passing run`}</dd>
            <dt className="text-muted-foreground">Started</dt><dd title={exactTime(e.created_at)}>{relativeTime(e.created_at)} by {e.started_by}</dd>
          </dl>
          {e.summary && e.summary.unavailable > 0 && (
            <p className="text-[12px] text-muted-foreground">{e.summary.unavailable} run{e.summary.unavailable === 1 ? "" : "s"} got no answer from the endpoint and {e.summary.unavailable === 1 ? "isn't" : "aren't"} counted.</p>
          )}
          <ScrollRegion label="Tasks" className="rounded-lg border border-border bg-card">
            <table className="w-full text-[13px]" data-testid="eval-tasks-table">
              <thead className="border-b border-border text-left text-[12px] text-muted-foreground">
                <tr>{["Task", "Passed", "First try", "Attempts", "Tokens", "Cost", "Time", "Runs"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium whitespace-nowrap">{h}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-border">
                {tasks.map((t) => <TaskRow key={t.name} t={t} />)}
              </tbody>
            </table>
          </ScrollRegion>
        </>
      )}
    </div>
  )
}

function TaskRow({ t }: { t: EvalTask }) {
  const s = t.summary
  return (
    <tr>
      <td className="px-3 py-2 align-top">
        <div className="font-medium">{t.name} <span className="text-[11px] font-normal text-muted-foreground">{t.kind}</span></div>
        <div className="text-[12px] text-muted-foreground">{t.description}</div>
      </td>
      <td className="px-3 py-2 align-top tabular-nums whitespace-nowrap">{passRate(s)}</td>
      <td className="px-3 py-2 align-top tabular-nums">{s.first_attempt_passes}</td>
      <td className="px-3 py-2 align-top tabular-nums">{meanAttempts(s)}</td>
      <td className="px-3 py-2 align-top tabular-nums">{totalTokens(s).toLocaleString("en-US")}</td>
      <td className="px-3 py-2 align-top tabular-nums">{usd(s.cost_usd)}</td>
      <td className="px-3 py-2 align-top tabular-nums whitespace-nowrap">{duration(s.wall_seconds)}</td>
      <td className="px-3 py-2 align-top"><div className="flex flex-wrap gap-1">{t.runs.map((r) => <RunChip key={r.index} r={r} />)}</div></td>
    </tr>
  )
}

function RunChip({ r }: { r: EvalRun }) {
  const failed = r.attempt_results.flatMap((a) => a.failed_checks.length ? [`attempt ${a.attempt}: ${a.failed_checks.join(", ")}`] : a.failure ? [`attempt ${a.attempt}: ${a.failure}`] : [])
  const title = `${r.outcome} after ${r.attempts} attempt${r.attempts === 1 ? "" : "s"}${failed.length ? `\n${failed.join("\n")}` : ""}`
  const tone = r.outcome === "passed" ? "border-ok/30 bg-ok-soft text-ok" : r.outcome === "failed" ? "border-bad/30 bg-bad-soft text-bad" : "border-border bg-muted text-muted-foreground"
  return (
    <Link to={`/runs/${r.run_id}`} title={title} aria-label={`Run ${r.index}: ${title}`}
      className={cn("inline-flex h-6 min-w-6 items-center justify-center rounded border px-1.5 text-[11px] tabular-nums outline-none focus-visible:ring-2 focus-visible:ring-ring", tone)}>
      {r.outcome === "passed" ? r.attempts : r.outcome === "failed" ? "✕" : "–"}
    </Link>
  )
}
