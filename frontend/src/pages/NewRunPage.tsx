import { useMemo, useState } from "react"
import { Link, useNavigate, useSearchParams } from "react-router"
import { useMutation, useQuery } from "@tanstack/react-query"
import { toast } from "sonner"
import { AlertTriangle, Globe, Lock, Play } from "lucide-react"
import { api, ApiError } from "@/lib/api"
import type { Policy } from "@/lib/types"
import { useMe } from "@/components/AppShell"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Input } from "@/components/ui/input"
import { PageHeader, Select, Switch } from "@/components/form"
import { Gate } from "@/components/Gate"
import { Skeleton } from "@/components/ui/skeleton"
import { num } from "@/lib/format"
import { cn } from "@/lib/utils"
import { ScrollRegion } from "@/components/ScrollRegion"
import { SetupChecklist } from "@/components/setup/SetupChecklist"
import { useOnboarding } from "@/lib/onboarding"

interface Catalog {
  configs: { name: string; title: string; sensitive: boolean; error?: string; invariants: string[];
             approval?: { approved: boolean; task?: string; approved_by?: string; problem?: string }
             tables: { name: string; source_table: string; estimated_rows: number | null; estimated_chunks: number | null; sample: string;
                       quarantine: string | null; columns: { name: string; sensitive: boolean; key: boolean }[] }[] }[]
  endpoints: { name: string; locality: "internal" | "external"; model: string; supports_tools: boolean; stub: boolean }[]
  default_endpoint: string
  tasks: string[]
}

const POLICIES: { value: Policy; label: string; help: string }[] = [
  { value: "masked", label: "Masked", help: "Text and timestamps become shape-preserving fakes; numbers stay real. Recommended." },
  { value: "schema_only", label: "Schema only", help: "The model sees schemas, check names, key ranges and counts, and no values." },
  { value: "raw", label: "Raw", help: "The model sees real values. Sensitive columns are always described, never sent." },
]

export function NewRunPage() {
  const nav = useNavigate()
  const { data: me } = useMe()
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: () => api.get<Catalog>("/catalog") })
  const onboarding = useOnboarding()
  const [params] = useSearchParams()
  const [picked, setConfig] = useState<string | null>(null)
  const [endpoint, setEndpoint] = useState<string | null>(null)
  const [pickedTask, setTask] = useState<string | null>(null)
  const [policy, setPolicy] = useState<Policy>("masked")
  // A project's first run is a dry run unless someone turns it off: ?dry=1 or ?dry=0 decides, else whether a run exists yet.
  const [dryChoice, setDryRun] = useState<boolean | null>(params.get("dry") === "1" ? true : params.get("dry") === "0" ? false : null)
  const firstRun = onboarding.data ? !onboarding.data.steps.find((x) => x.id === "first_run")?.done : true
  const dryRun = dryChoice ?? firstRun
  // Start on the project's own checker config (demo projects call theirs "demo").
  const projectConfig = (onboarding.data?.steps.find((x) => x.id === "describe")?.detail as { config?: string } | undefined)?.config
  const config = picked ?? (projectConfig && catalog.data?.configs.some((x) => x.name === projectConfig) ? projectConfig : "demo")
  const [attempts, setAttempts] = useState(3)
  const [sabotage, setSabotage] = useState(false)
  const c = catalog.data
  const cfg = c?.configs.find((x) => x.name === config)
  // A contract runs with the task it was approved with.
  const task = pickedTask ?? cfg?.approval?.task ?? (c?.tasks.includes(config) ? config : "demo")
  const unapproved = cfg && cfg.approval && !cfg.approval.approved ? cfg.approval.problem ?? "This contract hasn't been approved." : null
  const wrongTask = cfg?.approval?.approved && cfg.approval.task && cfg.approval.task !== task
    ? `${cfg.name} was approved with the task ${cfg.approval.task}, not ${task}.` : null
  const def = c?.endpoints.find((x) => x.name === c.default_endpoint)
  // A config with sensitive columns can only run on an internal model: start on one instead of a refusal.
  const fallback = !endpoint && cfg?.sensitive && def?.locality === "external" ? c?.endpoints.find((x) => x.locality === "internal") : undefined
  const ep = c?.endpoints.find((x) => x.name === (endpoint ?? fallback?.name ?? c.default_endpoint))
  const refusal = cfg?.sensitive && ep?.locality === "external"
    ? `${cfg.name} has sensitive columns, so it can only use internal endpoints; ${ep.name} is external.` : unapproved ?? wrongTask
  const canStart = me?.roles.includes("operator")
  const notReady = onboarding.data?.ready === false
  const start = useMutation({
    mutationFn: () => api.post<{ id: string }>("/runs", { config, task, endpoint: ep?.name, policy, dry_run: dryRun, max_attempts: attempts, sabotage: !!ep?.stub && sabotage }),
    onSuccess: (r) => { toast.success(`Started ${r.id}`); nav(`/runs/${r.id}`) },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Couldn't start the run"),
  })
  const totals = useMemo(() => ({
    rows: cfg?.tables.reduce((a, t) => a + (t.estimated_rows ?? 0), 0) ?? 0,
    chunks: cfg?.tables.reduce((a, t) => a + (t.estimated_chunks ?? 0), 0) ?? 0,
  }), [cfg])

  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-4 px-4 py-4">
      <PageHeader title="New run" description="The model writes the transforms; Amigo samples, loads and checks them. Nothing goes live until someone approves." />
      {notReady && <SetupChecklist />}
      {catalog.isLoading && <Skeleton className="h-80" />}
      {c && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,420px)_minmax(0,1fr)]">
          <form className="space-y-4 rounded-lg border border-border bg-card p-4" onSubmit={(e) => { e.preventDefault(); if (!refusal && !notReady) start.mutate() }}>
            <Field label="Checker config" id="config">
              <Select id="config" value={config} onChange={(e) => setConfig(e.target.value)}>
                {c.configs.map((x) => <option key={x.name} value={x.name}>{x.name}{x.approval && !x.approval.approved ? " (not approved)" : ""}{x.sensitive ? " (has sensitive columns)" : ""}</option>)}
              </Select>
            </Field>
            <Field label="Task description" id="task">
              <Select id="task" value={task} onChange={(e) => setTask(e.target.value)}>
                {c.tasks.map((t) => <option key={t} value={t}>{t}</option>)}
              </Select>
            </Field>
            <Field label="Model endpoint" id="endpoint">
              <Select id="endpoint" value={ep?.name} onChange={(e) => setEndpoint(e.target.value)}>
                {c.endpoints.map((x) => <option key={x.name} value={x.name}>{x.name} · {x.model} · {x.locality}</option>)}
              </Select>
              {fallback && <p className="text-[12px] text-muted-foreground">Using {fallback.name}: {cfg?.name} has sensitive columns, and the default, {def?.name}, is external.</p>}
            </Field>
            <fieldset className="space-y-1.5">
              <legend className="mb-1 text-[13px] font-medium">What the model may see</legend>
              {POLICIES.map((p) => (
                <label key={p.value} className={cn("flex cursor-pointer gap-2.5 rounded-md border p-2.5", policy === p.value ? "border-primary/60 bg-accent/50" : "border-border hover:bg-muted/50")}>
                  <input type="radio" name="policy" value={p.value} checked={policy === p.value} onChange={() => setPolicy(p.value)} className="mt-1 accent-[var(--primary)]" />
                  <span><span className="font-medium">{p.label}</span><span className="block text-[12px] text-muted-foreground">{p.help}</span></span>
                </label>
              ))}
            </fieldset>
            <div className="flex items-center justify-between gap-3 rounded-md border border-border p-2.5">
              <Label htmlFor="dry" className="flex-col items-start gap-0.5">
                <span>Dry run</span>
                <span className="text-[12px] font-normal text-muted-foreground">Sample run in staging only; never touches the target.</span>
              </Label>
              <Switch id="dry" label="Dry run" checked={dryRun} onChange={setDryRun} />
            </div>
            {ep?.stub && (
              <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-warn/40 bg-warn/[0.06] p-2.5" data-testid="sabotage">
                <input type="checkbox" checked={sabotage} onChange={(e) => setSabotage(e.target.checked)} className="mt-1 accent-[var(--primary)]" />
                <span>
                  <span className="font-medium">Sabotage the first attempt</span>
                  <span className="block text-[12px] text-muted-foreground">Demo only (stub endpoint): attempt 1 submits SQL that drops customers with no email. Watch the checker catch it and the retry fix it.</span>
                </span>
              </label>
            )}
            <Field label="Maximum attempts" id="attempts">
              <Input id="attempts" type="number" min={1} max={10} value={attempts} onChange={(e) => setAttempts(Math.max(1, Math.min(10, Number(e.target.value) || 1)))} className="w-24 font-mono" />
            </Field>
            {refusal && (
              <p role="alert" className="flex gap-2 rounded-md border border-bad/30 border-l-4 border-l-bad bg-bad/[0.06] p-2.5 text-[13px]">
                <AlertTriangle className="mt-0.5 size-4 shrink-0 text-bad" aria-hidden />
                <span>This run would be refused. {refusal} {unapproved ? <Link to="/contracts" className="text-primary underline underline-offset-2">Review and approve contracts</Link> : wrongTask ? "Pick the approved task." : "Choose an internal endpoint, or an untagged config with synthetic data."}</span>
              </p>
            )}
            <Gate reason={!canStart ? "Starting runs needs the operator role." : notReady ? "Finish setup first: the checklist above shows what's left." : null}>
              <Button type="submit" disabled={!canStart || notReady || !!refusal || start.isPending} className="w-full sm:w-auto"><Play /> {dryRun ? "Start dry run" : "Start run"}</Button>
            </Gate>
          </form>

          <section aria-labelledby="preview-h" className="space-y-4 rounded-lg border border-border bg-card p-4">
            <div>
              <h2 id="preview-h" className="font-semibold">What this run will check</h2>
              <p className="text-[12px] text-muted-foreground">{cfg?.title} · about {num(totals.rows)} rows in {num(totals.chunks)} chunks</p>
            </div>
            {ep && (
              <p className="flex items-center gap-2 text-[13px]">
                {ep.locality === "internal" ? <Lock className="size-4 text-muted-foreground" aria-hidden /> : <Globe className="size-4 text-muted-foreground" aria-hidden />}
                <span><span className="font-mono">{ep.model}</span> via <span className="font-mono">{ep.name}</span> ({ep.locality}){ep.supports_tools ? "" : " · fenced SQL, no tool calls"}</span>
              </p>
            )}
            <ScrollRegion label="Tables this run will check">
              <table className="w-full text-[13px]">
                <thead className="text-left text-[12px] text-muted-foreground">
                  <tr><th scope="col" className="py-1 pr-3 font-medium">Table</th><th scope="col" className="py-1 pr-3 text-right font-medium">Rows</th><th scope="col" className="py-1 pr-3 text-right font-medium">Chunks</th><th scope="col" className="py-1 font-medium">Compared columns</th></tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {cfg?.tables.map((t) => (
                    <tr key={t.name} className="align-top">
                      <td className="py-1.5 pr-3 font-mono text-[12px]">{t.source_table} → {t.name}{t.quarantine && <span className="block font-sans text-[11px] text-muted-foreground">quarantines {t.quarantine.replaceAll("_", " ")}</span>}</td>
                      <td className="py-1.5 pr-3 text-right font-mono text-[12px] tabular-nums">{num(t.estimated_rows)}</td>
                      <td className="py-1.5 pr-3 text-right font-mono text-[12px] tabular-nums">{num(t.estimated_chunks)}</td>
                      <td className="py-1.5">
                        <span className="flex flex-wrap gap-1">
                          {t.columns.map((col) => (
                            <span key={col.name} className={cn("inline-flex items-center gap-1 rounded border px-1.5 font-mono text-[11px]", col.sensitive ? "border-warn/40 text-foreground" : "border-border text-muted-foreground")}>
                              {col.sensitive && <Lock className="size-3 text-warn" aria-label="sensitive" />}{col.name}{col.key ? " (key)" : ""}
                            </span>
                          ))}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollRegion>
            {cfg?.sensitive && <p className="text-[12px] text-muted-foreground"><Lock className="mr-1 inline size-3 text-warn" aria-hidden />Sensitive columns are never sent to a model or shown to people as values, under any policy.</p>}
            <div>
              <h3 className="text-[13px] font-medium">Invariants ({cfg?.invariants.length ?? 0})</h3>
              <ul className="mt-1 flex flex-wrap gap-1">
                {cfg?.invariants.map((i) => <li key={i} className="rounded border border-border px-1.5 font-mono text-[11px] text-muted-foreground">{i}</li>)}
              </ul>
            </div>
          </section>
        </div>
      )}
    </div>
  )
}

function Field({ label, id, children }: { label: string; id: string; children: React.ReactNode }) {
  return <div className="space-y-1.5"><Label htmlFor={id}>{label}</Label>{children}</div>
}
