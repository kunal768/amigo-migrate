import { useMemo, useState } from "react"
import { Link } from "react-router"
import { useQuery } from "@tanstack/react-query"
import { ShieldAlert } from "lucide-react"
import { api } from "@/lib/api"
import { exactTime, relativeTime } from "@/lib/format"
import { PageHeader, Select, Switch } from "@/components/form"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"
import { ScrollRegion } from "@/components/ScrollRegion"

interface Entry { id: number; ts: string; user: string; role: string; action: string; run_id: string | null; detail: Record<string, unknown> }

const REFUSALS = /^(denied|login_failed|login_locked|login_blocked)$|_refused$|_rejected$/
export const isRefusal = (a: string) => REFUSALS.test(a)

function summary(e: Entry): string {
  const d = e.detail
  if (e.action === "denied") return d.reason === "separation_of_duties" ? `separation of duties (tried to ${d.attempted})` : `needs ${d.permission} · ${d.method} ${d.path}`
  if (d.diff) return String(d.diff).split("\n").filter((l) => /^[+-][^+-]/.test(l)).slice(0, 2).join("  ")
  const keep = Object.entries(d).filter(([k]) => !["config_hash", "diff"].includes(k))
  const parts = keep.map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
  if (d.config_hash) parts.push(`config ${String(d.config_hash).slice(0, 12)}`)
  return parts.join(" · ")
}

export function AuditPage() {
  const audit = useQuery({ queryKey: ["audit"], queryFn: () => api.get<Entry[]>("/audit"), refetchInterval: 10_000 })
  const [run, setRun] = useState("")
  const [user, setUser] = useState("")
  const [action, setAction] = useState("")
  const [onlyRefusals, setOnlyRefusals] = useState(false)
  const all = audit.data ?? []
  const users = useMemo(() => [...new Set(all.map((e) => e.user))].sort(), [all])
  const actions = useMemo(() => [...new Set(all.map((e) => e.action))].sort(), [all])
  const shown = all.filter((e) => (!run || (e.run_id ?? "").includes(run.trim())) && (!user || e.user === user)
    && (!action || e.action === action) && (!onlyRefusals || isRefusal(e.action)))
  return (
    <div className="mx-auto w-full max-w-[1600px] space-y-4 px-4 py-4">
      <PageHeader title="Audit log" description="Every action and refusal, with who did it and in which role. Read-only." />
      <div className="flex flex-wrap items-end gap-3 rounded-lg border border-border bg-card p-3">
        <div className="space-y-1"><Label htmlFor="f-run">Run</Label><Input id="f-run" placeholder="mig-…" value={run} onChange={(e) => setRun(e.target.value)} className="w-44 font-mono" /></div>
        <div className="space-y-1"><Label htmlFor="f-user">User</Label>
          <Select id="f-user" value={user} onChange={(e) => setUser(e.target.value)} className="w-36"><option value="">Everyone</option>{users.map((u) => <option key={u}>{u}</option>)}</Select></div>
        <div className="space-y-1"><Label htmlFor="f-action">Action</Label>
          <Select id="f-action" value={action} onChange={(e) => setAction(e.target.value)} className="w-44"><option value="">All actions</option>{actions.map((a) => <option key={a}>{a}</option>)}</Select></div>
        <div className="flex items-center gap-2 pb-1.5"><Switch id="f-ref" label="Only refusals" checked={onlyRefusals} onChange={setOnlyRefusals} /><Label htmlFor="f-ref">Only refusals</Label></div>
        <p className="ml-auto pb-1.5 text-[12px] text-muted-foreground" aria-live="polite">{shown.length} of {all.length} entries</p>
      </div>
      {audit.isLoading && <Skeleton className="h-64" />}
      {!audit.isLoading && shown.length === 0 && <p className="rounded-lg border border-dashed border-border p-8 text-center text-muted-foreground">No entries match these filters.</p>}
      {shown.length > 0 && (
        <ScrollRegion label="Audit entries" className="rounded-lg border border-border bg-card">
          <table className="w-full text-[13px]" data-testid="audit-table">
            <thead className="border-b border-border text-left text-[12px] text-muted-foreground">
              <tr>{["When", "User", "Role", "Action", "Run", "Details"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium whitespace-nowrap">{h}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-border">
              {shown.map((e) => {
                const refused = isRefusal(e.action)
                return (
                  <tr key={e.id} data-refusal={refused || undefined} className={cn(refused && "bg-bad/[0.05]")}>
                    <td className="px-3 py-2 whitespace-nowrap"><time dateTime={e.ts} title={exactTime(e.ts)}>{relativeTime(e.ts)}</time></td>
                    <td className="px-3 py-2">{e.user}</td>
                    <td className="px-3 py-2 text-muted-foreground">{e.role}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      <span className={cn("inline-flex items-center gap-1 font-mono text-[12px]", refused && "text-bad")}>
                        {refused && <ShieldAlert className="size-3.5" aria-label="refused" />}{e.action}
                      </span>
                    </td>
                    <td className="px-3 py-2">{e.run_id ? <Link to={`/runs/${e.run_id}`} className="font-mono text-[12px] underline-offset-2 hover:underline">{e.run_id}</Link> : <span className="text-muted-foreground">–</span>}</td>
                    <td className="max-w-[520px] truncate px-3 py-2 font-mono text-[12px] text-muted-foreground" title={summary(e)}>{summary(e)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </ScrollRegion>
      )}
    </div>
  )
}
