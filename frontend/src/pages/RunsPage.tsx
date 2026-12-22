import { Link, useNavigate } from "react-router"
import { useQuery } from "@tanstack/react-query"
import { Globe, Lock, Plus } from "lucide-react"
import { api } from "@/lib/api"
import type { Run } from "@/lib/types"
import { StateBadge } from "@/components/run/badges"
import { duration, exactTime, num, relativeTime } from "@/lib/format"
import { useMe } from "@/components/AppShell"
import { Button } from "@/components/ui/button"
import { Gate } from "@/components/Gate"
import { PageHeader } from "@/components/form"
import { Skeleton } from "@/components/ui/skeleton"
import { ScrollRegion } from "@/components/ScrollRegion"
import { useEffect } from "react"
import { SetupChecklist } from "@/components/setup/SetupChecklist"
import { useOnboarding } from "@/lib/onboarding"
import { startTour, tourSeen } from "@/lib/tour"

export type RunRow = Run & { rows_moved: number | null; chunks_done: number | null; chunks_total: number | null; checks_passed: number | null; checks_total: number | null }

const POLICY = { masked: "Masked", schema_only: "Schema only", raw: "Raw" }

export function RunsPage() {
  const { data: me } = useMe()
  const nav = useNavigate()
  const runs = useQuery({ queryKey: ["runs"], queryFn: () => api.get<RunRow[]>("/runs"), refetchInterval: 5000 })
  const onboarding = useOnboarding()
  const ready = onboarding.data?.ready
  const canStart = me?.roles.includes("operator")
  const reason = !canStart ? "Starting runs needs the operator role." : ready === false ? "Finish setup first: the checklist shows what's left." : null
  const newRun = (
    <Gate reason={reason}>
      <Button data-tour="new-run" disabled={!!reason} onClick={() => nav("/runs/new")}><Plus /> New run</Button>
    </Gate>
  )
  // The tour runs once on its own, the first time someone sees this page; Help replays it.
  useEffect(() => {
    if (!me || !onboarding.data || tourSeen() || navigator.webdriver) return // browser tests start it from Help
    const t = setTimeout(startTour, 600)
    return () => clearTimeout(t)
  }, [me, onboarding.data])
  const list = runs.data ?? []
  return (
    <div className="mx-auto w-full max-w-[1600px] space-y-4 px-4 py-4">
      <PageHeader title="Runs" description="Every migration run, newest first. Updates every few seconds." actions={newRun} />
      <SetupChecklist />
      {runs.isLoading && <div className="space-y-2">{Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-11" />)}</div>}
      {!runs.isLoading && list.length === 0 && (
        <div className="rounded-lg border border-dashed border-border p-8 text-center text-muted-foreground">
          No runs yet. {!ready ? "Once setup is finished, start with a dry run." : canStart ? "Start one with New run. A dry run is the safe first try." : "An operator can start the first one."}
        </div>
      )}
      {list.length > 0 && (
        <>
          <ScrollRegion label="Runs" className="hidden rounded-lg border border-border bg-card md:block" data-tour="runs-list">
            <table className="w-full text-[13px]" data-testid="runs-table">
              <thead className="border-b border-border text-left text-[12px] text-muted-foreground">
                <tr>
                  {["Run", "Status", "Source → target", "Model", "Data", "Started", "Duration", "Attempts", "Rows moved", "Chunks", "Checks"].map((h, i) => (
                    <th key={h} scope="col" className={"px-3 py-2 font-medium whitespace-nowrap " + (i >= 6 ? "text-right" : "")}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {list.map((r) => (
                  <tr key={r.id} className="cursor-pointer hover:bg-muted/50" onClick={() => nav(`/runs/${r.id}`)}>
                    <td className="px-3 py-2"><Link to={`/runs/${r.id}`} onClick={(e) => e.stopPropagation()} className="font-mono text-[12px] text-foreground underline-offset-2 outline-none hover:underline focus-visible:underline">{r.id}</Link></td>
                    <td className="px-3 py-2"><StateBadge state={r.state} /></td>
                    <td className="px-3 py-2 whitespace-nowrap"><span className="font-mono text-[12px]">legacy → app</span> <span className="text-muted-foreground">· {r.config_file}</span></td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      <span className="inline-flex items-center gap-1">
                        {r.locality === "internal" ? <Lock className="size-3 text-muted-foreground" aria-label="internal" /> : <Globe className="size-3 text-muted-foreground" aria-label="external" />}
                        <span className="font-mono text-[12px]">{r.endpoint}</span>
                      </span>
                    </td>
                    <td className="px-3 py-2 text-muted-foreground">{POLICY[r.policy]}{r.dry_run ? " · dry run" : ""}</td>
                    <td className="px-3 py-2 whitespace-nowrap"><time dateTime={r.created_at} title={exactTime(r.created_at)}>{relativeTime(r.created_at)}</time> <span className="text-muted-foreground">· {r.started_by}</span></td>
                    <Num>{duration(r.wall_seconds)}</Num>
                    <Num>{r.attempt} / {r.max_attempts}</Num>
                    <Num>{r.rows_moved == null ? "–" : <>{num(r.rows_moved)}{!r.load_run_id && <span className="ml-1 font-sans text-[11px] text-muted-foreground">sample</span>}</>}</Num>
                    <Num>{r.chunks_total == null ? "–" : `${num(r.chunks_done)} / ${num(r.chunks_total)}`}</Num>
                    <Num>{r.checks_total == null ? "–" : `${r.checks_passed} / ${r.checks_total}`}</Num>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollRegion>
          <ul className="space-y-2 md:hidden" data-testid="runs-cards">
            {list.map((r) => (
              <li key={r.id}>
                <Link to={`/runs/${r.id}`} className="block space-y-1.5 rounded-lg border border-border bg-card p-3 outline-none hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-mono text-[12px]">{r.id}</span>
                    <StateBadge state={r.state} />
                  </div>
                  <p className="text-[12px] text-muted-foreground">
                    {r.config_file} · {r.endpoint} · {POLICY[r.policy]}{r.dry_run ? " · dry run" : ""} · {relativeTime(r.created_at)} by {r.started_by}
                  </p>
                  <p className="font-mono text-[12px] tabular-nums">
                    attempt {r.attempt}/{r.max_attempts}
                    {r.chunks_total != null && ` · ${num(r.chunks_done)}/${num(r.chunks_total)} chunks`}
                    {r.checks_total != null && ` · ${r.checks_passed}/${r.checks_total} checks`}
                  </p>
                </Link>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

function Num({ children }: { children: React.ReactNode }) {
  return <td className="px-3 py-2 text-right font-mono text-[12px] whitespace-nowrap tabular-nums">{children}</td>
}
