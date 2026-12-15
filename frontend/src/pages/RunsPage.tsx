import { Link } from "react-router"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import type { Run } from "@/lib/types"
import { StateBadge } from "@/components/run/badges"
import { exactTime, relativeTime } from "@/lib/format"

// Placeholder for build step 2 (the full runs list): enough to reach a run.
export function RunsPage() {
  const { data } = useQuery({ queryKey: ["runs"], queryFn: () => api.get<Run[]>("/runs") })
  return (
    <div className="mx-auto w-full max-w-[1600px] space-y-3 px-4 py-4">
      <h1 className="text-lg font-semibold tracking-tight">Runs</h1>
      <ul className="divide-y divide-border rounded-lg border border-border bg-card">
        {(data ?? []).map((r) => (
          <li key={r.id}>
            <Link to={`/runs/${r.id}`} className="flex items-center gap-3 px-4 py-2 hover:bg-muted/60">
              <StateBadge state={r.state} />
              <span className="font-mono text-[12px]">{r.id}</span>
              <span className="ml-auto text-[12px] text-muted-foreground" title={exactTime(r.created_at)}>{relativeTime(r.created_at)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  )
}
