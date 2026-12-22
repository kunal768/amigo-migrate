import { Link } from "react-router"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { exactTime, relativeTime, usd } from "@/lib/format"
import { meanAttempts, passRate, stateLabel, totalTokens, type Evaluation } from "@/lib/evals"
import { PageHeader } from "@/components/form"
import { ScrollRegion } from "@/components/ScrollRegion"
import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"

export function EvalBadge({ e }: { e: Pick<Evaluation, "state" | "complete"> }) {
  const s = stateLabel(e)
  const tone = { ok: "bg-ok-soft text-ok border-ok/30", warn: "bg-warn-soft text-warn border-warn/30", muted: "bg-muted text-muted-foreground border-border" }[s.tone]
  return <span data-testid="eval-badge" className={cn("inline-flex h-6 items-center rounded-md border px-2 text-xs font-medium", tone)}>{s.label}</span>
}

export function EvalsPage() {
  const list = useQuery({ queryKey: ["evaluations"], queryFn: () => api.get<Evaluation[]>("/evaluations"), refetchInterval: 10000 })
  const rows = list.data ?? []
  return (
    <div className="mx-auto w-full max-w-[1600px] space-y-4 px-4 py-4">
      <PageHeader title="Model evaluations" description="How well each model endpoint wrote transforms on the evaluation suite: dry runs on staging, judged by the checker." />
      {list.isLoading && <Skeleton className="h-24" />}
      {!list.isLoading && rows.length === 0 && (
        <div className="rounded-lg border border-dashed border-border p-8 text-center text-muted-foreground">
          No evaluations yet. Run <code className="font-mono text-[12px]">amigo eval --endpoint NAME</code> to measure one.
        </div>
      )}
      {rows.length > 0 && (
        <ScrollRegion label="Evaluations" className="rounded-lg border border-border bg-card">
          <table className="w-full text-[13px]" data-testid="evaluations-table">
            <thead className="border-b border-border text-left text-[12px] text-muted-foreground">
              <tr>{["Endpoint", "Mode", "Passed", "First try", "Attempts", "Tokens", "Cost", "Status", "Started"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium whitespace-nowrap">{h}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((e) => (
                <tr key={e.id}>
                  <td className="px-3 py-2">
                    <Link to={`/evals/${e.id}`} className="font-medium underline-offset-2 outline-none hover:underline focus-visible:underline">{e.endpoint}</Link>
                    <div className="font-mono text-[11px] text-muted-foreground">{e.model}</div>
                  </td>
                  <td className="px-3 py-2">{e.mode}</td>
                  <td className="px-3 py-2 tabular-nums whitespace-nowrap">{passRate(e.summary)}</td>
                  <td className="px-3 py-2 tabular-nums">{e.summary?.first_attempt_passes ?? "–"}</td>
                  <td className="px-3 py-2 tabular-nums">{meanAttempts(e.summary)}</td>
                  <td className="px-3 py-2 tabular-nums">{e.summary ? totalTokens(e.summary).toLocaleString("en-US") : "–"}</td>
                  <td className="px-3 py-2 tabular-nums">{usd(e.summary?.cost_usd)}</td>
                  <td className="px-3 py-2"><EvalBadge e={e} /></td>
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground" title={exactTime(e.created_at)}>{relativeTime(e.created_at)} · {e.suite}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollRegion>
      )}
    </div>
  )
}
