import { useState } from "react"
import { Link, useNavigate } from "react-router"
import { useMutation, useQuery } from "@tanstack/react-query"
import { ShieldCheck } from "lucide-react"
import { api, ApiError } from "@/lib/api"
import { exactTime, relativeTime } from "@/lib/format"
import type { Verification } from "@/lib/verify"
import { useMe } from "@/components/AppShell"
import { Gate } from "@/components/Gate"
import { PageHeader, Select } from "@/components/form"
import { SetupChecklist } from "@/components/setup/SetupChecklist"
import { ScrollRegion } from "@/components/ScrollRegion"
import { VerifyBadge } from "@/components/VerifyBadge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"

interface Catalog { configs: { name: string; title?: string; error?: string }[] }

export function VerifyPage() {
  const { data: me } = useMe()
  const canStart = !!me?.roles.includes("operator")
  const list = useQuery({ queryKey: ["verifications"], queryFn: () => api.get<Verification[]>("/verifications"), refetchInterval: 5000 })
  const rows = list.data ?? []
  return (
    <div className="mx-auto w-full max-w-[1600px] space-y-4 px-4 py-4">
      <PageHeader title="Verify" description="Check a migration that another tool loaded: the same chunk checks and report, with no agent, no writes and no cutover." />
      <SetupChecklist />
      <StartForm canStart={canStart} />
      {list.isLoading && <Skeleton className="h-24" />}
      {!list.isLoading && rows.length === 0 && (
        <div className="rounded-lg border border-dashed border-border p-8 text-center text-muted-foreground">No verifications yet.</div>
      )}
      {rows.length > 0 && (
        <ScrollRegion label="Verifications" className="rounded-lg border border-border bg-card">
          <table className="w-full text-[13px]" data-testid="verifications-table">
            <thead className="border-b border-border text-left text-[12px] text-muted-foreground">
              <tr>{["Verification", "Status", "Config", "Target", "Checks", "Started"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-medium whitespace-nowrap">{h}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((v) => (
                <tr key={v.id}>
                  <td className="px-3 py-2"><Link to={`/verify/${v.id}`} className="font-mono text-[12px] underline-offset-2 outline-none hover:underline focus-visible:underline">{v.id}</Link></td>
                  <td className="px-3 py-2"><VerifyBadge state={v.state} interrupted={v.interrupted} /></td>
                  <td className="px-3 py-2">{v.config}</td>
                  <td className="px-3 py-2 font-mono text-[12px]">{v.db}.{v.target_schema}</td>
                  <td className="px-3 py-2 tabular-nums">{v.checks_total == null ? "–" : `${v.checks_passed} of ${v.checks_total}`}</td>
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground" title={exactTime(v.created_at)}>{relativeTime(v.created_at)} · {v.started_by}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollRegion>
      )}
    </div>
  )
}

function StartForm({ canStart }: { canStart: boolean }) {
  const nav = useNavigate()
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: () => api.get<Catalog>("/catalog") })
  const configs = (catalog.data?.configs ?? []).filter((c) => !c.error)
  const [config, setConfig] = useState("demo")
  const [db, setDb] = useState<"target" | "staging">("target")
  const [schema, setSchema] = useState("app")
  const [quarantine, setQuarantine] = useState("")
  const [runId, setRunId] = useState("")
  const [error, setError] = useState<string | null>(null)
  const start = useMutation({
    mutationFn: () => api.post<{ id: string }>("/verifications", {
      config, db, target_schema: schema.trim(),
      quarantine_table: quarantine.trim() || null, run_id: runId.trim() || null,
    }),
    onSuccess: (r) => nav(`/verify/${r.id}`),
    onError: (e) => setError(e instanceof ApiError ? e.message : "Couldn't start the verification"),
  })
  return (
    <form className="grid gap-3 rounded-lg border border-border bg-card p-4 sm:grid-cols-2 lg:grid-cols-6" aria-label="Start a verification"
      onSubmit={(e) => { e.preventDefault(); setError(null); start.mutate() }}>
      <div className="space-y-1"><Label htmlFor="v-config">Checker config</Label>
        <Select id="v-config" value={config} onChange={(e) => setConfig(e.target.value)}>
          {configs.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
        </Select></div>
      <div className="space-y-1"><Label htmlFor="v-db">Database</Label>
        <Select id="v-db" value={db} onChange={(e) => setDb(e.target.value as "target" | "staging")}>
          <option value="target">target</option><option value="staging">staging</option>
        </Select></div>
      <div className="space-y-1"><Label htmlFor="v-schema">Schema</Label>
        <Input id="v-schema" className="font-mono" value={schema} onChange={(e) => setSchema(e.target.value)} required /></div>
      <div className="space-y-1 lg:col-span-2"><Label htmlFor="v-q">Quarantine table (optional)</Label>
        <Input id="v-q" className="font-mono" placeholder="amigo_meta.rejected_rows" value={quarantine} onChange={(e) => setQuarantine(e.target.value)} /></div>
      <div className="space-y-1"><Label htmlFor="v-run">Run id (optional)</Label>
        <Input id="v-run" className="font-mono" value={runId} onChange={(e) => setRunId(e.target.value)} disabled={!quarantine.trim()} /></div>
      <p className="text-[12px] text-muted-foreground sm:col-span-2 lg:col-span-5">
        Uses the server's read-only connections. Without a quarantine table, rows the config sets aside count as missing.
      </p>
      <div className="flex items-end justify-end">
        <Gate reason={canStart ? null : "Starting a verification needs the operator role."}>
          <Button type="submit" disabled={!canStart || start.isPending}><ShieldCheck /> Verify</Button>
        </Gate>
      </div>
      {error && <p role="alert" className="rounded-md border border-bad/30 border-l-4 border-l-bad bg-bad/[0.06] p-2 text-[12px] sm:col-span-2 lg:col-span-6">{error}</p>}
    </form>
  )
}
