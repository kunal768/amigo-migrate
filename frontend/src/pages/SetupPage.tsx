import { useState } from "react"
import { Link, useSearchParams } from "react-router"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import {
  ArrowLeft, ArrowRight, BookOpen, Bot, Circle, CircleCheck, CircleX, Database, KeyRound, Loader2, Lock, Play, Plus, ShieldCheck, Table2,
} from "lucide-react"
import { api, ApiError } from "@/lib/api"
import { useOnboarding, sourceOf, stepHint, type Onboarding, type SourceInfo, type StepId } from "@/lib/onboarding"
import { useMe } from "@/components/AppShell"
import { Button, buttonVariants } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, Switch } from "@/components/form"
import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"
import { DraftForm } from "@/components/DraftForm"

const DOCS = "https://github.com/kunal768/amigo-migrate/blob/main/docs"
const fail = (e: unknown) => toast.error(e instanceof ApiError ? e.message : "Something went wrong")

const STEPS: { id: StepId; label: string; icon: typeof Database }[] = [
  { id: "connections", label: "Databases", icon: Database },
  { id: "model", label: "Model", icon: Bot },
  { id: "describe", label: "Describe", icon: Table2 },
  { id: "contract", label: "Approve", icon: ShieldCheck },
  { id: "first_run", label: "First run", icon: Play },
]

/** The guided setup: connect databases, choose and test a model, describe the migration, approve the contract,
 *  start a dry run. */
export function SetupPage() {
  const { data: me } = useMe()
  const onboarding = useOnboarding()
  const [params, setParams] = useSearchParams()
  // Without a step in the address, open the first unfinished one, and stay there while it gets done.
  const [start, setStart] = useState<StepId | null>(null)
  if (start === null && onboarding.data) setStart(firstOpen(onboarding.data))
  const current = (STEPS.find((s) => s.id === params.get("step"))?.id ?? start ?? "connections") as StepId
  const index = STEPS.findIndex((s) => s.id === current)
  const go = (id: StepId) => setParams({ step: id }, { replace: false })
  const admin = me?.roles.includes("admin")

  return (
    <div className="mx-auto w-full max-w-[1200px] px-4 py-6 sm:py-8">
      <div className="max-w-3xl">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">Set up Amigo</h1>
        <p className="mt-2 text-[15px] text-muted-foreground">
          Five steps before the first run. Everything you enter is saved in this project's <code className="font-mono text-[13px]">.env</code> and
          config files on the server, and you can change it here later.
        </p>
      </div>
      {!admin && me && (
        <p role="status" className="mt-4 rounded-lg border border-border bg-card p-3 text-[14px]">
          You can see where setup stands. Changing it needs the admin role, so ask an admin to finish the open steps.
        </p>
      )}
      <div className="mt-6 grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[240px_minmax(0,1fr)]">
        <nav aria-label="Setup steps" data-tour="setup-steps" className="min-w-0">
          <ol className="flex gap-2 overflow-x-auto lg:flex-col">
            {STEPS.map((s, i) => {
              const step = onboarding.data?.steps.find((x) => x.id === s.id)
              const active = s.id === current
              return (
                <li key={s.id} className="shrink-0">
                  <button type="button" onClick={() => go(s.id)} aria-current={active ? "step" : undefined}
                    className={cn("flex w-full items-center gap-3 rounded-lg border px-3 py-2.5 text-left outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                      active ? "border-primary/50 bg-primary/[0.06]" : "border-transparent hover:bg-muted")}>
                    {step?.done ? <CircleCheck className="size-5 shrink-0 text-ok" aria-label="done" />
                      : <span className={cn("grid size-5 shrink-0 place-items-center rounded-full border text-[11px] font-semibold", active ? "border-primary text-primary" : "border-muted-foreground/50 text-muted-foreground")}>{i + 1}</span>}
                    <span className="text-[14px] font-medium">{s.label}</span>
                  </button>
                </li>
              )
            })}
          </ol>
        </nav>
        <section aria-live="polite" className="min-w-0">
          {onboarding.isLoading && <Skeleton className="h-96" />}
          {onboarding.data && (
            <>
              {current === "connections" && <DatabasesStep data={onboarding.data} admin={!!admin} />}
              {current === "model" && <ModelStep admin={!!admin} />}
              {current === "describe" && <DescribeStep data={onboarding.data} />}
              {current === "contract" && <ContractStep data={onboarding.data} />}
              {current === "first_run" && <FirstRunStep data={onboarding.data} />}
              <div className="mt-6 flex items-center justify-between gap-3 border-t border-border pt-4">
                {index > 0 ? <Button variant="outline" size="lg" onClick={() => go(STEPS[index - 1].id)}><ArrowLeft /> Back</Button> : <span />}
                {index < STEPS.length - 1 && <Button size="lg" onClick={() => go(STEPS[index + 1].id)}>Next: {STEPS[index + 1].label} <ArrowRight /></Button>}
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  )
}

function firstOpen(data?: Onboarding): StepId {
  return data?.steps.find((s) => !s.done)?.id ?? "connections"
}

function StepIntro({ title, children, done, hint }: { title: string; children: React.ReactNode; done?: boolean; hint?: string }) {
  return (
    <header className="mb-5">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-xl font-semibold">{title}</h2>
        {done !== undefined && (
          <span className={cn("rounded-full px-2 py-0.5 text-[12px] font-medium", done ? "bg-ok-soft text-foreground" : "bg-muted text-muted-foreground")}>
            {done ? "Done" : "To do"}
          </span>
        )}
      </div>
      <div className="mt-1.5 max-w-3xl space-y-1 text-[14px] text-muted-foreground">{children}</div>
      {hint && <p className="mt-2 text-[13px]">{hint}</p>}
    </header>
  )
}

type Result = { ok: boolean; message: string }

function TestResult({ result }: { result?: Result | null }) {
  if (!result) return null
  return (
    <p role="status" className={cn("flex items-start gap-2 rounded-md border p-2.5 text-[13px]", result.ok ? "border-ok/30 bg-ok/[0.06]" : "border-bad/30 bg-bad/[0.06]")}>
      {result.ok ? <CircleCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden /> : <CircleX className="mt-0.5 size-4 shrink-0 text-bad" aria-hidden />}
      <span>{result.message}</span>
    </p>
  )
}

// ---------------------------------------------------------------- databases

interface Conn {
  name: string; title: string; purpose: string; kind: "postgres" | "mongodb"; read_only: boolean; env: string
  configured: boolean; host?: string; port?: number; database?: string; user?: string; secret_set?: boolean; invalid?: boolean
}

/** One database, and the logins Amigo uses on it. Staging and target have two: one that writes and one that can only read. */
interface Db {
  id: string; title: string; engine: string; what: string; why?: string
  logins: { slot: string; label: string; help: string; read_only: boolean }[]
}

function databases(sourceKind: string): Db[] {
  const mongo = sourceKind === "mongodb"
  return [
    { id: "source", title: "Source", engine: mongo ? "MongoDB" : "PostgreSQL",
      what: "The database you're migrating from. Amigo only reads it and never writes to it.",
      logins: [{ slot: mongo ? "source_mongodb" : "source", label: "Read-only login", read_only: true,
                 help: mongo ? "A MongoDB user with only the read role." : "A role that can only SELECT." }] },
    { id: "staging", title: "Staging", engine: "PostgreSQL",
      what: "A scratch database for dry runs: Amigo loads a sample here and checks it. Nothing in it is kept.",
      why: "Two logins on one database: Amigo loads with the first, and the checker reads with the second, which can't write. So a mistake in a transform can't change what the checker sees.",
      logins: [
        { slot: "staging", label: "Loader login (read-write)", read_only: false, help: "Can create schemas and tables." },
        { slot: "staging_read", label: "Checker login (read-only)", read_only: true, help: "Can only SELECT." },
      ] },
    { id: "target", title: "Target", engine: "PostgreSQL",
      what: "Where the data ends up. Amigo builds a shadow copy next to your live tables and swaps it in only after someone approves.",
      why: "Two logins for the same reason as staging. Only the loader login can ever change the target.",
      logins: [
        { slot: "target_write", label: "Loader login (read-write)", read_only: false, help: "Can create schemas and swap them in at cutover." },
        { slot: "target_read", label: "Checker login (read-only)", read_only: true, help: "Can only SELECT." },
      ] },
  ]
}

/** What Amigo reads from and writes to, said once at the top of the databases step and on the front page. */
function Supported({ sourceKind, config }: { sourceKind: string; config: string }) {
  return (
    <section aria-labelledby="supported-h" className="mb-5 rounded-xl border border-border bg-card p-4" data-testid="supported-sources">
      <h3 id="supported-h" className="text-[15px] font-semibold">What Amigo connects to</h3>
      <dl className="mt-2 grid gap-x-6 gap-y-1 text-[14px] sm:grid-cols-[auto_1fr]">
        <dt className="text-muted-foreground">Reads from</dt><dd>PostgreSQL or MongoDB</dd>
        <dt className="text-muted-foreground">Writes to</dt><dd>PostgreSQL (staging and target)</dd>
      </dl>
      <p className="mt-2 text-[13px] text-muted-foreground">
        This project reads from <strong className="text-foreground">{sourceKind === "mongodb" ? "MongoDB" : "PostgreSQL"}</strong>, as{" "}
        <code className="font-mono text-[12px]">configs/{config}.toml</code> says. An admin can switch it on the Source card.{" "}
        <a className="text-primary underline underline-offset-2" href={`${DOCS}/mongodb.md`} target="_blank" rel="noreferrer">MongoDB sources</a>
      </p>
    </section>
  )
}

function DatabasesStep({ data, admin }: { data: Onboarding; admin: boolean }) {
  const step = data.steps.find((s) => s.id === "connections")!
  const source = sourceOf(data)
  const kind = source.kind
  const conns = useQuery({ queryKey: ["admin-conns"], queryFn: () => api.get<Conn[]>("/admin/connections"), enabled: admin })
  const dbs = databases(kind)
  return (
    <div data-tour="setup-databases">
      <StepIntro title="Connect your databases" done={step.done} hint={stepHint(step)}>
        <p>Three databases: the source you migrate from, staging for dry runs, and the target where the data goes. They can live on one server or on several.</p>
      </StepIntro>
      <Supported sourceKind={kind} config={source.config} />
      {!admin && (
        <ul className="space-y-2">
          {dbs.map((db) => {
            const ok = db.logins.every((l) => step.detail[l.slot])
            return (
              <li key={db.id} className="flex items-center gap-2 rounded-lg border border-border bg-card p-3 text-[14px]">
                {ok ? <CircleCheck className="size-4 text-ok" aria-label="connected" /> : <Circle className="size-4 text-muted-foreground" aria-label="not connected" />}
                {db.title} ({db.engine})
              </li>
            )
          })}
        </ul>
      )}
      {admin && conns.isLoading && <Skeleton className="h-64" />}
      {admin && conns.data && (
        <div className="space-y-3">
          {dbs.map((db) => <DatabaseCard key={`${db.id}-${kind}`} db={db} conns={conns.data}
            source={db.id === "source" ? source : undefined} />)}
        </div>
      )}
    </div>
  )
}

/** The Source card's engine choice: PostgreSQL or MongoDB (with its database). Saved in the project's checker config. */
function SourceKind({ source }: { source: SourceInfo }) {
  const qc = useQueryClient()
  const [choice, setChoice] = useState<SourceInfo["kind"]>(source.kind)
  const [database, setDatabase] = useState(source.database ?? "")
  const switching = choice !== source.kind
  const changed = switching || (choice === "mongodb" && database.trim() !== (source.database ?? ""))
  const save = useMutation({
    mutationFn: () => api.put<{ kind: string; cleared_login: string[]; config_error: string | null }>("/setup/source",
      { kind: choice, database: choice === "mongodb" ? database.trim() : undefined }),
    onSuccess: (r) => {
      for (const key of ["onboarding", "admin-conns", "catalog"]) qc.invalidateQueries({ queryKey: [key] })
      toast.success(r.kind === "mongodb" ? `The source is now MongoDB, database ${database.trim()}.` : "The source is now PostgreSQL.")
      if (r.config_error) toast.warning("The tables in the checker config are written for the other kind of source. The Describe step says what to change.")
    },
    onError: fail,
  })
  const options = [{ id: "postgres", label: "PostgreSQL" }, { id: "mongodb", label: "MongoDB" }] as const
  return (
    <form className="space-y-3 border-t border-border p-4" data-testid="source-kind" onSubmit={(e) => { e.preventDefault(); if (changed) save.mutate() }}>
      <div className="flex flex-wrap items-center gap-3">
        <span id="source-kind-label" className="text-[13px] font-medium">Reads from</span>
        <div role="radiogroup" aria-labelledby="source-kind-label" className="inline-flex rounded-lg border border-border p-0.5">
          {options.map((o) => (
            <label key={o.id} className={cn("cursor-pointer rounded-md px-3 py-1.5 text-[13px] has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50",
              choice === o.id ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted")}>
              <input type="radio" name="source-kind" value={o.id} checked={choice === o.id} onChange={() => setChoice(o.id)} className="sr-only" />
              {o.label}
            </label>
          ))}
        </div>
        {choice === "mongodb" && (
          <div className="flex items-center gap-2">
            <Label htmlFor="source-database" className="text-[13px]">Database</Label>
            <Input id="source-database" value={database} onChange={(e) => setDatabase(e.target.value)} className="h-9 w-44 font-mono" autoComplete="off" spellCheck={false} placeholder="shop" />
          </div>
        )}
      </div>
      {changed && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg bg-muted/60 p-3 text-[13px]">
          <p className="min-w-0 flex-1">
            {switching
              ? <>Switching changes <code className="font-mono text-[12px]">[source]</code> in <code className="font-mono text-[12px]">configs/{source.config}.toml</code> and clears the saved source login, so you connect and test the new one.</>
              : <>Saves the database name in <code className="font-mono text-[12px]">configs/{source.config}.toml</code>.</>}
          </p>
          <Button type="submit" disabled={save.isPending || (choice === "mongodb" && !database.trim())}>
            {save.isPending && <Loader2 className="animate-spin" />} {switching ? `Switch to ${choice === "mongodb" ? "MongoDB" : "PostgreSQL"}` : "Save database"}
          </Button>
          <Button type="button" variant="ghost" onClick={() => { setChoice(source.kind); setDatabase(source.database ?? "") }}>Cancel</Button>
        </div>
      )}
    </form>
  )
}

function DatabaseCard({ db, conns, source }: { db: Db; conns: Conn[]; source?: SourceInfo }) {
  const qc = useQueryClient()
  const slots = db.logins.map((l) => conns.find((c) => c.name === l.slot)).filter((c): c is Conn => !!c)
  const configured = slots.length === db.logins.length && slots.every((c) => c.configured && !c.invalid)
  const first = slots.find((c) => c.configured && !c.invalid)
  const mongo = db.engine === "MongoDB"
  const [open, setOpen] = useState(!configured)
  const [useUrl, setUseUrl] = useState(mongo)
  const [server, setServer] = useState({ host: first?.host ?? "localhost", port: String(first?.port ?? (mongo ? 27017 : 5432)), database: first?.database ?? "" })
  const [logins, setLogins] = useState(() => Object.fromEntries(db.logins.map((l) => {
    const c = conns.find((x) => x.name === l.slot)
    return [l.slot, { user: c?.user ?? "", password: "", url: "" }]
  })))
  const [results, setResults] = useState<Record<string, Result>>({})
  const body = (slot: string) => useUrl ? { url: logins[slot].url }
    : { ...server, user: logins[slot].user, password: logins[slot].password || undefined }
  const testAll = useMutation({
    mutationFn: async (fromForm: boolean) => Object.fromEntries(await Promise.all(db.logins.map(async (l) =>
      [l.slot, await api.post<Result>(`/admin/connections/${l.slot}/test`, fromForm ? body(l.slot) : undefined)] as const))),
    onSuccess: setResults, onError: fail,
  })
  const save = useMutation({
    mutationFn: async () => { for (const l of db.logins) await api.put(`/admin/connections/${l.slot}`, body(l.slot)) },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["admin-conns"] }); qc.invalidateQueries({ queryKey: ["onboarding"] })
      setOpen(false); testAll.mutate(false)
    },
    onError: fail,
  })
  const id = (k: string) => `${db.id}-${k}`
  const setLogin = (slot: string, k: "user" | "password" | "url") => (e: React.ChangeEvent<HTMLInputElement>) =>
    setLogins({ ...logins, [slot]: { ...logins[slot], [k]: e.target.value } })
  const shown = Object.entries(results)
  return (
    <article className="rounded-xl border border-border bg-card" data-testid={`db-${db.id}`}>
      <div className="flex flex-wrap items-start gap-3 p-4">
        <span className={cn("mt-0.5 grid size-9 shrink-0 place-items-center rounded-lg", configured ? "bg-ok/10 text-ok" : "bg-muted text-muted-foreground")}>
          <Database className="size-4" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="flex flex-wrap items-center gap-2 text-[15px] font-semibold">
            {db.title}
            <span className="rounded-full border border-border px-2 py-0.5 text-[12px] font-normal text-muted-foreground">{db.engine}</span>
          </h3>
          <p className="text-[13px] text-muted-foreground">{db.what}</p>
          {first ? (
            <p className="mt-1 font-mono text-[12px]">{first.host}:{first.port}/{first.database}
              <span className="font-sans text-muted-foreground"> · {slots.filter((c) => c.configured).map((c) => c.user).join(" and ")}</span>
            </p>
          ) : <p className="mt-1 text-[12px] text-muted-foreground">Not connected yet</p>}
        </div>
        <div className="flex gap-2">
          {configured && <Button variant="outline" onClick={() => testAll.mutate(false)} disabled={testAll.isPending}>
            {testAll.isPending && !open ? <Loader2 className="animate-spin" /> : null} Test
          </Button>}
          <Button variant={configured ? "ghost" : "default"} onClick={() => setOpen(!open)} aria-expanded={open}>
            {open ? "Close" : configured ? "Change" : "Connect"}
          </Button>
        </div>
      </div>
      {source && <SourceKind source={source} />}
      {shown.length > 0 && !open && <div className="space-y-2 px-4 pb-4">{shown.map(([slot, r]) => <LoginResult key={slot} label={db.logins.find((l) => l.slot === slot)!.label} result={r} />)}</div>}
      {open && (
        <form className="space-y-4 border-t border-border p-4" onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
          {db.why && <p className="rounded-lg bg-muted/60 p-3 text-[13px]">{db.why}</p>}
          <div className="flex items-center gap-3 text-[13px]">
            <Switch id={id("url-mode")} label="Paste connection URLs instead" checked={useUrl} onChange={setUseUrl} />
            <Label htmlFor={id("url-mode")} className="font-normal">Paste connection URLs instead</Label>
          </div>
          {!useUrl && (
            <fieldset className="grid gap-3 sm:grid-cols-6">
              <legend className="mb-2 text-[13px] font-medium">Server</legend>
              <Field label="Host" id={id("host")} className="sm:col-span-3"><Input id={id("host")} value={server.host} onChange={(e) => setServer({ ...server, host: e.target.value })} className="h-10" /></Field>
              <Field label="Port" id={id("port")} className="sm:col-span-1"><Input id={id("port")} value={server.port} onChange={(e) => setServer({ ...server, port: e.target.value })} inputMode="numeric" className="h-10 font-mono" /></Field>
              <Field label="Database" id={id("database")} className="sm:col-span-2"><Input id={id("database")} value={server.database} onChange={(e) => setServer({ ...server, database: e.target.value })} className="h-10" /></Field>
            </fieldset>
          )}
          {db.logins.map((l) => {
            const c = conns.find((x) => x.name === l.slot)
            return (
              <fieldset key={l.slot} className="grid gap-3 sm:grid-cols-2" data-testid={`login-${l.slot}`}>
                <legend className="mb-1 text-[13px] font-medium">{l.label} <span className="font-normal text-muted-foreground">· {l.help}</span></legend>
                {useUrl ? (
                  <Field label="Connection URL" id={id(`${l.slot}-url`)} className="sm:col-span-2">
                    <Input id={id(`${l.slot}-url`)} value={logins[l.slot].url} onChange={setLogin(l.slot, "url")} className="h-10 font-mono" autoComplete="off" spellCheck={false}
                      placeholder={mongo ? "mongodb://user:password@host:27017/db" : "postgresql://user:password@host:5432/db"} />
                  </Field>
                ) : (
                  <>
                    <Field label="User" id={id(`${l.slot}-user`)}><Input id={id(`${l.slot}-user`)} value={logins[l.slot].user} onChange={setLogin(l.slot, "user")} className="h-10" autoComplete="off" /></Field>
                    <Field label="Password" id={id(`${l.slot}-password`)}>
                      <Input id={id(`${l.slot}-password`)} type="password" value={logins[l.slot].password} onChange={setLogin(l.slot, "password")} className="h-10" autoComplete="new-password"
                        placeholder={c?.secret_set ? "Leave blank to keep it" : ""} />
                    </Field>
                  </>
                )}
                {results[l.slot] && <div className="sm:col-span-2"><LoginResult label={l.label} result={results[l.slot]} /></div>}
              </fieldset>
            )
          })}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" size="lg" disabled={save.isPending}>{save.isPending && <Loader2 className="animate-spin" />} Save and test</Button>
            <Button type="button" variant="outline" size="lg" disabled={testAll.isPending} onClick={() => testAll.mutate(true)}>
              {testAll.isPending && <Loader2 className="animate-spin" />} Test without saving
            </Button>
          </div>
        </form>
      )}
    </article>
  )
}

function LoginResult({ label, result }: { label: string; result: Result }) {
  return <TestResult result={{ ok: result.ok, message: `${label}: ${result.message}` }} />
}

function Field({ label, id, className, children }: { label: string; id: string; className?: string; children: React.ReactNode }) {
  return <div className={cn("space-y-1.5", className)}><Label htmlFor={id}>{label}</Label>{children}</div>
}

// ---------------------------------------------------------------- model

interface Endpoint { base_url: string; model: string; api_key_env?: string; locality: "internal" | "external"; supports_tools: boolean; key_set: boolean }

const PRESETS = [
  { id: "ollama", label: "Ollama on this machine", name: "local-ollama", base_url: "http://localhost:11434/v1", model: "qwen2.5-coder:7b", locality: "internal", supports_tools: false, key: false,
    help: "Free and private. Install Ollama, then run: ollama pull qwen2.5-coder:7b" },
  { id: "vllm", label: "vLLM or another server you run", name: "my-server", base_url: "http://localhost:8001/v1", model: "", locality: "internal", supports_tools: true, key: false,
    help: "Any server with an OpenAI-compatible /v1/chat/completions API inside your network." },
  { id: "claude", label: "Claude (Anthropic API)", name: "claude", base_url: "https://api.anthropic.com/v1/", model: "", locality: "external", supports_tools: true, key: true,
    help: "Uses Anthropic's OpenAI-compatible endpoint. Needs an API key from the Claude Console." },
  { id: "hosted", label: "Another hosted API", name: "hosted", base_url: "https://", model: "", locality: "external", supports_tools: true, key: true,
    help: "OpenAI, OpenRouter, a company gateway: anything OpenAI-compatible." },
] as const

function ModelStep({ admin }: { admin: boolean }) {
  const qc = useQueryClient()
  const { data } = useOnboarding()
  const step = data!.steps.find((s) => s.id === "model")!
  const eps = useQuery({ queryKey: ["admin-endpoints"], queryFn: () => api.get<{ default_endpoint: string; endpoints: Record<string, Endpoint> }>("/admin/endpoints"), enabled: admin })
  const [adding, setAdding] = useState(false)
  const tables = data!.steps.find((s) => s.id === "describe")!.detail as { config?: string }
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: () => api.get<Catalog>("/catalog"), retry: false })
  const sensitive = catalog.data?.configs.find((c) => c.name === tables.config)?.sensitive ? tables.config ?? null : null
  const choose = useMutation({
    mutationFn: (name: string) => api.put("/admin/default-endpoint", { name }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["admin-endpoints"] }); qc.invalidateQueries({ queryKey: ["onboarding"] }); qc.invalidateQueries({ queryKey: ["catalog"] }) },
    onError: fail,
  })
  return (
    <div data-tour="setup-model">
      <StepIntro title="Choose a model" done={step.done} hint={stepHint(step)}>
        <p>A harness is only as good as the model behind it. The model writes the transforms; it never grades its own work and never sees tagged sensitive values.</p>
        <p>Pick the one new runs use by default. Tables with sensitive columns can only use a model marked internal. <a className="text-primary underline underline-offset-2" href={`${DOCS}/models.md`} target="_blank" rel="noreferrer">Which models work well</a></p>
      </StepIntro>
      {!admin && <p className="text-[14px] text-muted-foreground">An admin chooses the model.</p>}
      {admin && eps.isLoading && <Skeleton className="h-48" />}
      {admin && eps.data && (
        <div className="space-y-3">
          <fieldset className="space-y-3">
            <legend className="sr-only">Default model</legend>
            {Object.entries(eps.data.endpoints).map(([name, ep]) => (
              <EndpointCard key={name} name={name} ep={ep} isDefault={name === eps.data.default_endpoint} onChoose={() => choose.mutateAsync(name)}
                sensitiveConfig={sensitive} />
            ))}
          </fieldset>
          {adding ? <AddEndpoint onDone={() => setAdding(false)} existing={Object.keys(eps.data.endpoints)} />
            : <Button variant="outline" size="lg" onClick={() => setAdding(true)}><Plus /> Add a model</Button>}
        </div>
      )}
    </div>
  )
}

function EndpointCard({ name, ep, isDefault, onChoose, sensitiveConfig }: { name: string; ep: Endpoint; isDefault: boolean; onChoose: () => Promise<unknown>; sensitiveConfig: string | null }) {
  const qc = useQueryClient()
  const [key, setKey] = useState("")
  const [result, setResult] = useState<Result | null>(null)
  const needsKey = !!ep.api_key_env || ep.locality === "external"
  const test = useMutation({ mutationFn: () => api.post<Result>(`/admin/endpoints/${name}/test`), onSuccess: setResult, onError: fail })
  const saveKey = useMutation({
    mutationFn: () => api.post(`/admin/endpoints/${name}/key`, { key }),
    onSuccess: () => { setKey(""); toast.success("Key saved. It won't be shown again."); qc.invalidateQueries({ queryKey: ["admin-endpoints"] }); qc.invalidateQueries({ queryKey: ["onboarding"] }); test.mutate() },
    onError: fail,
  })
  return (
    <article className={cn("rounded-xl border bg-card p-4", isDefault ? "border-primary/50 ring-1 ring-primary/20" : "border-border")} data-testid={`endpoint-${name}`}>
      <div className="flex flex-wrap items-start gap-3">
        <input type="radio" name="default-endpoint" id={`ep-${name}`} checked={isDefault} className="mt-1.5 size-4 accent-[var(--primary)]"
          onChange={() => { setResult(null); onChoose().then(() => { if (!needsKey || ep.key_set) test.mutate() }).catch(() => undefined) }} />
        <label htmlFor={`ep-${name}`} className="min-w-0 flex-1 cursor-pointer">
          <span className="flex flex-wrap items-center gap-2">
            <span className="text-[15px] font-semibold">{name}</span>
            {isDefault && <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[12px] font-medium text-primary">Default</span>}
            <span className="rounded-full border border-border px-2 py-0.5 text-[12px] text-muted-foreground">{ep.locality === "internal" ? "Internal: data stays on your network" : "External: hosted"}</span>
          </span>
          <span className="mt-1 block font-mono text-[12px] text-muted-foreground">{ep.model} · {ep.base_url}</span>
        </label>
        <Button variant="outline" onClick={() => test.mutate()} disabled={test.isPending}>{test.isPending && <Loader2 className="animate-spin" />} Test</Button>
      </div>
      {needsKey && (
        <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (key.trim()) saveKey.mutate() }}>
          <div className="min-w-[240px] flex-1 space-y-1.5">
            <Label htmlFor={`key-${name}`} className="gap-1.5"><KeyRound className="size-3.5" aria-hidden /> API key {ep.key_set && <span className="font-normal text-ok">saved</span>}</Label>
            <Input id={`key-${name}`} type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off" className="h-10"
              placeholder={ep.key_set ? "Enter a new key to replace it" : "Paste the key"} />
          </div>
          <Button type="submit" size="lg" disabled={!key.trim() || saveKey.isPending}>Save key</Button>
        </form>
      )}
      {isDefault && ep.locality === "external" && sensitiveConfig && (
        <p className="mt-3 rounded-md border border-warn/40 bg-warn/[0.06] p-2.5 text-[13px]">
          {sensitiveConfig}.toml has sensitive columns, so its runs can only use an internal model. New runs on it will use an internal one
          instead of {name}. Pick an internal model as the default to avoid the switch.
        </p>
      )}
      {result && <div className="mt-3"><TestResult result={result} /></div>}
    </article>
  )
}

function AddEndpoint({ onDone, existing }: { onDone: () => void; existing: string[] }) {
  const qc = useQueryClient()
  const [preset, setPreset] = useState<(typeof PRESETS)[number]>(PRESETS[0])
  const [form, setForm] = useState<{ name: string; base_url: string; model: string; locality: string; supports_tools: boolean; key: string }>(
    { name: unique(PRESETS[0].name, existing), base_url: PRESETS[0].base_url, model: PRESETS[0].model, locality: PRESETS[0].locality, supports_tools: PRESETS[0].supports_tools, key: "" })
  const pick = (id: string) => {
    const p = PRESETS.find((x) => x.id === id)!
    setPreset(p)
    setForm({ name: unique(p.name, existing), base_url: p.base_url, model: p.model, locality: p.locality, supports_tools: p.supports_tools, key: "" })
  }
  const add = useMutation({
    mutationFn: async () => {
      await api.put(`/admin/endpoints/${form.name}`, { base_url: form.base_url, model: form.model, locality: form.locality, supports_tools: form.supports_tools, context_window: 32768, ...(preset.key ? {} : { api_key_env: "" }) })
      if (form.key.trim()) await api.post(`/admin/endpoints/${form.name}/key`, { key: form.key.trim() })
    },
    onSuccess: () => { toast.success(`Added ${form.name}`); qc.invalidateQueries({ queryKey: ["admin-endpoints"] }); qc.invalidateQueries({ queryKey: ["onboarding"] }); onDone() },
    onError: fail,
  })
  return (
    <form className="space-y-4 rounded-xl border border-border bg-card p-4" onSubmit={(e) => { e.preventDefault(); add.mutate() }} data-testid="add-endpoint">
      <h3 className="text-[15px] font-semibold">Add a model</h3>
      <div className="grid gap-2 sm:grid-cols-2">
        {PRESETS.map((p) => (
          <label key={p.id} className={cn("flex cursor-pointer gap-2.5 rounded-lg border p-3", preset.id === p.id ? "border-primary/60 bg-primary/[0.05]" : "border-border hover:bg-muted/50")}>
            <input type="radio" name="preset" checked={preset.id === p.id} onChange={() => pick(p.id)} className="mt-1 accent-[var(--primary)]" />
            <span><span className="text-[14px] font-medium">{p.label}</span><span className="block text-[12px] text-muted-foreground">{p.help}</span></span>
          </label>
        ))}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name" id="ep-name"><Input id="ep-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className="h-10 font-mono" /></Field>
        <Field label="Model" id="ep-model"><Input id="ep-model" value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })} className="h-10 font-mono" required
          placeholder={preset.id === "claude" ? "a Claude model id from the Console" : "model name"} /></Field>
        <Field label="Base URL" id="ep-url" className="sm:col-span-2"><Input id="ep-url" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} className="h-10 font-mono" required /></Field>
        <Field label="Where it runs" id="ep-locality">
          <Select id="ep-locality" value={form.locality} onChange={(e) => setForm({ ...form, locality: e.target.value })} className="h-10">
            <option value="internal">Internal: inside your network</option>
            <option value="external">External: a hosted service</option>
          </Select>
        </Field>
        <div className="flex items-center justify-between gap-3 rounded-lg border border-border px-3">
          <Label htmlFor="ep-tools" className="font-normal">Supports tool calls</Label>
          <Switch id="ep-tools" label="Supports tool calls" checked={form.supports_tools} onChange={(v) => setForm({ ...form, supports_tools: v })} />
        </div>
        {preset.key && (
          <Field label="API key" id="ep-key" className="sm:col-span-2"><Input id="ep-key" type="password" value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} className="h-10" autoComplete="off"
            placeholder="Saved to .env, never shown again" /></Field>
        )}
      </div>
      <div className="flex gap-2">
        <Button type="submit" size="lg" disabled={add.isPending}>{add.isPending && <Loader2 className="animate-spin" />} Add model</Button>
        <Button type="button" variant="ghost" size="lg" onClick={onDone}>Cancel</Button>
      </div>
    </form>
  )
}

function unique(name: string, existing: string[]) {
  if (!existing.includes(name)) return name
  let i = 2
  while (existing.includes(`${name}-${i}`)) i++
  return `${name}-${i}`
}

// ---------------------------------------------------------------- tables

interface Catalog { configs: { name: string; title?: string; error?: string; sensitive?: boolean; tables?: { name: string; source_table: string; estimated_rows: number | null; columns: { name: string; sensitive: boolean }[] }[] }[] }

function DescribeStep({ data }: { data: Onboarding }) {
  const step = data.steps.find((s) => s.id === "describe")!
  const d = step.detail as { config: string; tables: number; error: string | null; source_kind: string; draft: boolean; example?: boolean }
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: () => api.get<Catalog>("/catalog"), retry: false })
  const cfg = catalog.data?.configs.find((c) => c.name === d.config)
  return (
    <div data-tour="setup-describe">
      <StepIntro title="Describe the migration" done={step.done} hint={stepHint(step)}>
        <p>
          Say in plain words what should move and what the rules are. A model drafts the contract: the checker config (tables, keys, how source
          columns map to target columns, quarantine rules, invariants) and the task description the transform model gets.
        </p>
        <p>The draft is for review, not for running. You check it on the next step. <a className="text-primary underline underline-offset-2" href={`${DOCS}/drafting.md`} target="_blank" rel="noreferrer">How drafting works</a></p>
      </StepIntro>
      {d.error && (
        <div role="alert" className="mb-4 rounded-lg border border-bad/30 border-l-4 border-l-bad bg-bad/[0.06] p-3 text-[13px]">
          <p className="font-medium">configs/{d.config}.toml has an error</p>
          <pre className="mt-1 font-mono text-[12px] whitespace-pre-wrap">{d.error}</pre>
        </div>
      )}
      {d.draft ? (
        <div className="rounded-lg border border-border bg-card p-4 text-[14px]">
          <p>A draft of <span className="font-mono">{d.config}</span> is waiting for review.</p>
          <Link to={`/contracts/${d.config}`} className={cn(buttonVariants({ size: "sm" }), "mt-2")}>Review the draft</Link>
        </div>
      ) : (
        <div className="rounded-lg border border-border bg-card p-4"><DraftForm defaultName={d.config} /></div>
      )}
      {cfg?.tables && !d.error && (
        <>
          <h3 className="mt-5 mb-2 text-[14px] font-medium">
            {d.example ? <>The example <span className="font-mono">amigo init</span> wrote in configs/{d.config}.toml (a draft replaces it)</> : <>The contract now: configs/{d.config}.toml</>}
          </h3>
          <ul className="space-y-2">
            {cfg.tables.map((t) => (
              <li key={t.name} className="rounded-lg border border-border bg-card p-3">
                <p className="font-mono text-[13px]">{t.source_table} → {t.name}</p>
                <p className="mt-1 flex flex-wrap gap-1">
                  {t.columns.map((c) => (
                    <span key={c.name} className={cn("inline-flex items-center gap-1 rounded border px-1.5 font-mono text-[11px]", c.sensitive ? "border-warn/40" : "border-border text-muted-foreground")}>
                      {c.sensitive && <Lock className="size-3 text-warn" aria-label="sensitive" />}{c.name}
                    </span>
                  ))}
                </p>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

function ContractStep({ data }: { data: Onboarding }) {
  const step = data.steps.find((s) => s.id === "contract")!
  const d = step.detail as { config: string; task: string; draft: boolean; approved: boolean; approved_by?: string; problem?: string; ddl_pending?: boolean; ddl_draft?: boolean }
  return (
    <div data-tour="setup-contract">
      <StepIntro title="Review and approve the contract" done={step.done} hint={stepHint(step)}>
        <p>
          On the Review screen you see the draft item by item, with the model's reason for each, against the contract approved now (if any).
          Accept, edit or remove each item, answer the open questions and edit the task description.
        </p>
        <p>An approver other than the person who asked for the draft approves it. Runs use only an approved contract whose files still match.</p>
        <p>If the target has no tables yet, the tables are drafted from the approved contract next, and approved on their own.</p>
      </StepIntro>
      <div className="rounded-lg border border-border bg-card p-4 text-[14px]">
        {d.draft
          ? <><p>The draft of <span className="font-mono">{d.config}</span> is waiting.</p><Link to={`/contracts/${d.config}`} className={cn(buttonVariants({ size: "sm" }), "mt-2")}>Review the draft</Link></>
          : d.ddl_pending
            ? <><p>The contract is approved. The target has no tables yet: {d.ddl_draft ? "its DDL draft is waiting for review." : "draft its DDL from the approved contract."}</p>
                <Link to={d.ddl_draft ? `/contracts/${d.config}/ddl` : "/contracts"} className={cn(buttonVariants({ size: "sm" }), "mt-2")}>{d.ddl_draft ? "Review the DDL" : "Draft the DDL"}</Link></>
          : d.approved
            ? <p><span className="font-mono">configs/{d.config}.toml</span> and <span className="font-mono">tasks/{d.task}.md</span> are approved{d.approved_by && <> by {d.approved_by}</>}.</p>
            : <><p>{d.problem}</p><Link to="/contracts" className={cn(buttonVariants({ size: "sm", variant: "outline" }), "mt-2")}>Contracts</Link></>}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- first run

function FirstRunStep({ data }: { data: Onboarding }) {
  const step = data.steps.find((s) => s.id === "first_run")!
  // Blocking: what a run can't start without. An untested model only gets a suggestion.
  const open = data.ready ? [] : data.steps.filter((s) => s.id !== "first_run" && !s.done)
  const model = data.steps.find((s) => s.id === "model")!
  return (
    <div data-tour="setup-first-run">
      <StepIntro title="Start a dry run" done={step.done}>
        <p>A dry run is the safe first try. The model writes the transforms, Amigo loads a sample into staging and checks it, and the target isn't touched.</p>
        <p>When it passes, start a full run. It loads every chunk into a shadow copy, and an approver reads the report before anything goes live.</p>
      </StepIntro>
      {open.length > 0 ? (
        <div className="rounded-lg border border-border bg-card p-4 text-[14px]">
          <p className="font-medium">Finish these first:</p>
          <ul className="mt-2 space-y-1">
            {open.map((s) => <li key={s.id} className="flex gap-2"><Circle className="mt-1 size-3.5 text-muted-foreground" aria-hidden /> {s.title}. <span className="text-muted-foreground">{stepHint(s)}</span></li>)}
          </ul>
        </div>
      ) : (
        <>
        {!model.done && (
          <p className="mb-3 rounded-lg border border-warn/40 bg-warn/[0.06] p-3 text-[14px]">
            {stepHint(model)} A dry run works without the test, but if the model can't answer, the run fails at its first step.
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Link to="/runs/new?dry=1" className={buttonVariants({ size: "lg" })}><Play /> Start a dry run</Link>
          <a href={`${DOCS}/demo.md`} target="_blank" rel="noreferrer" className={buttonVariants({ size: "lg", variant: "outline" })}><BookOpen /> See what a run looks like</a>
        </div>
        </>
      )}
    </div>
  )
}
