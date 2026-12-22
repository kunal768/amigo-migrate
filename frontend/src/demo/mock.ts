// A clickable preview of the UI with sample data: a fresh install, from the front page through setup
// to the first dry run. Only built with VITE_DEMO=1 (npm run build:demo); never part of the real app.

import samples from "./sample-runs.json"

type Result = { status: number; body: unknown }

const now = () => Math.floor(Date.now() / 1000)
const iso = () => new Date().toISOString()

interface Slot { name: string; title: string; purpose: string; kind: "postgres" | "mongodb"; read_only: boolean; env: string; saved?: { host: string; port: number; database: string; user: string } }

const state = {
  users: [] as { username: string; roles: string[]; created_at: number }[],
  session: null as string | null,
  slots: [
    { name: "source", title: "Source (read-only)", purpose: "The database you migrate from. Amigo only reads it.", kind: "postgres", read_only: true, env: "SOURCE_DSN" },
    { name: "source_mongodb", title: "Source, MongoDB (read-only)", purpose: "Instead of a Postgres source.", kind: "mongodb", read_only: true, env: "SOURCE_MONGODB_URI" },
    { name: "staging", title: "Staging (read-write)", purpose: "A scratch database for dry runs and sample loads. Amigo writes here.", kind: "postgres", read_only: false, env: "STAGING_DSN" },
    { name: "staging_read", title: "Staging (read-only)", purpose: "The checker reads staging through this read-only role.", kind: "postgres", read_only: true, env: "STAGING_READ_DSN" },
    { name: "target_read", title: "Target (read-only)", purpose: "The database you migrate into, read by the checker and the agent.", kind: "postgres", read_only: true, env: "TARGET_READ_DSN" },
    { name: "target_write", title: "Target (read-write)", purpose: "Loads the shadow copy and swaps it in at cutover. Only the engine uses it.", kind: "postgres", read_only: false, env: "TARGET_WRITE_DSN" },
  ] as Slot[],
  default_endpoint: "local-ollama",
  endpoints: {
    "local-ollama": { base_url: "http://localhost:11434/v1", model: "qwen2.5-coder:7b", api_key_env: "", locality: "internal", supports_tools: false, key_set: false },
  } as Record<string, { base_url: string; model: string; api_key_env: string; locality: string; supports_tools: boolean; key_set: boolean }>,
  tested: new Set<string>(),
  audit: [] as { id: number; ts: string; user: string; role: string; action: string; run_id: null; detail: Record<string, unknown> }[],
}

function audit(action: string, detail: Record<string, unknown> = {}) {
  state.audit.unshift({ id: state.audit.length + 1, ts: iso(), user: state.session ?? "system", role: "admin", action, run_id: null, detail })
}

const WANTED = ["source", "staging", "staging_read", "target_read", "target_write"]

function onboarding() {
  const conns = Object.fromEntries(WANTED.map((n) => [n, !!state.slots.find((s) => s.name === n)!.saved]))
  const ep = state.endpoints[state.default_endpoint]
  const modelOk = !!ep && (!ep.api_key_env || ep.key_set)
  const tested = state.tested.has(state.default_endpoint)
  const steps = [
    { id: "connections", title: "Connect your databases", done: Object.values(conns).every(Boolean), detail: conns },
    { id: "model", title: "Choose a model", done: modelOk && tested, detail: { default_endpoint: state.default_endpoint, model: ep?.model, needs_key: !!ep?.api_key_env && !ep.key_set, tested } },
    { id: "tables", title: "Describe the tables to migrate", done: true, detail: { config: "migration", tables: 2, error: null, source_kind: "postgres" } },
  ]
  const ready = steps[0].done && modelOk && steps[2].done
  return { ready, steps: [...steps, { id: "first_run", title: "Start a dry run", done: previewRuns.length > 0, detail: {} }] }
}

const CATALOG = {
  configs: [{
    name: "migration", title: "legacy.customers and orders into app", sensitive: true,
    invariants: ["order_totals_match", "every_order_has_a_customer", "no_future_created_at"],
    tables: [
      { name: "customers", source_table: "legacy.customers", key: "id", chunk_rows: 10000, estimated_rows: 120000, estimated_chunks: 12, sample: "1%", quarantine: null,
        columns: [{ name: "id", sensitive: false, key: true }, { name: "email", sensitive: true, key: false }, { name: "full_name", sensitive: true, key: false }, { name: "created_at", sensitive: false, key: false }] },
      { name: "orders", source_table: "legacy.orders", key: "id", chunk_rows: 10000, estimated_rows: 480000, estimated_chunks: 48, sample: "1%", quarantine: "orphan_orders",
        columns: [{ name: "id", sensitive: false, key: true }, { name: "customer_id", sensitive: false, key: false }, { name: "amount", sensitive: false, key: false }, { name: "status", sensitive: false, key: false }] },
    ],
  }],
  get endpoints() {
    return Object.entries(state.endpoints).map(([name, e]) => ({ name, locality: e.locality, model: e.model, supports_tools: e.supports_tools, stub: false }))
  },
  get default_endpoint() { return state.default_endpoint },
  tasks: ["migration"],
}

const describe = (s: Slot) => s.saved
  ? { name: s.name, title: s.title, purpose: s.purpose, kind: s.kind, read_only: s.read_only, env: s.env, configured: true, ...s.saved, secret_set: true }
  : { name: s.name, title: s.title, purpose: s.purpose, kind: s.kind, read_only: s.read_only, env: s.env, configured: false }

function dsnParts(b: Record<string, string>) {
  if (b.url) {
    try {
      const u = new URL(b.url.replace(/^postgres(ql)?:/, "http:"))
      return { host: u.hostname, port: Number(u.port || 5432), database: u.pathname.slice(1), user: decodeURIComponent(u.username) }
    } catch {
      return null
    }
  }
  if (!b.host || !b.database || !b.user) return null
  return { host: b.host, port: Number(b.port || 5432), database: b.database, user: b.user }
}

function testSlot(s: Slot, parts: ReturnType<typeof dsnParts>) {
  if (!parts) return { ok: false, message: "Fill in the host, database and user, or paste a connection URL." }
  if (parts.host === "wrong") return { ok: false, message: `Couldn't connect: could not translate host name "wrong" to address.` }
  if (s.read_only && /writer|admin|postgres/.test(parts.user))
    return { ok: false, message: `Connected, but ${parts.user} can write (it has INSERT on legacy.customers). Use a role that can only read.` }
  return s.read_only
    ? { ok: true, message: "Connected to PostgreSQL 16.4. The role is read-only." }
    : { ok: true, message: "Connected to PostgreSQL 16.4. The role can create schemas." }
}

const me = () => ({ username: state.session, roles: ["viewer", "operator", "approver", "admin"], via: "session", can_reveal: false, settings: { separation_of_duties: false } })

function handle(method: string, path: string, body: Record<string, string>): Result {
  const [route] = path.split("?")
  let m0: RegExpMatchArray | null
  const ok = (b: unknown): Result => ({ status: 200, body: b })
  const err = (status: number, detail: unknown): Result => ({ status, body: { detail } })

  if (route === "/setup" && method === "GET") return ok({ needed: state.users.length === 0 })
  if (route === "/setup" && method === "POST") {
    if (body.code.replace(/\W/g, "").toUpperCase() !== "AMIGO2024") return err(400, "That setup code isn't right. Copy it from the terminal where amigo serve is running. (In this preview it's AMIGO-2024.)")
    state.users.push({ username: body.username, roles: ["viewer", "operator", "approver", "admin"], created_at: now() })
    state.session = body.username
    audit("first_admin_created", { username: body.username })
    return ok({ username: body.username })
  }
  if (route === "/auth/login") {
    if (!state.users.some((u) => u.username === body.username)) return err(401, "Wrong username or password.")
    state.session = body.username
    return ok({})
  }
  if (route === "/auth/logout") { state.session = null; return ok({}) }
  if (!state.session) return err(401, "Sign in first.")
  if (route === "/me") return ok(me())
  if (route === "/onboarding") return ok(onboarding())
  if (route === "/catalog") return ok(CATALOG)
  if (route === "/runs" && method === "GET") return ok(previewRuns.map(runRow).reverse())
  if (route === "/runs" && method === "POST") {
    const missing = onboarding()
    if (!missing.ready) return err(409, { message: "Amigo isn't fully set up yet. Finish the Setup page first.", setup: true })
    const r = startPreviewRun((body as unknown as { dry_run?: boolean }).dry_run ? "dry" : "full")
    audit("run_started", { run: r.id, dry_run: r.kind === "dry" })
    return { status: 202, body: { id: r.id, state: "PENDING" } }
  }
  m0 = route.match(/^\/runs\/(mig-[\w]+)(\/chunks|\/report|\/approve|\/reject|\/rollback)?$/)
  if (m0) {
    const r = previewRuns.find((x) => x.id === m0![1])
    if (!r) return err(404, "Not in this preview.")
    if (!m0[2]) return ok(runNow(r))
    if (m0[2] === "/chunks") return ok(chunksNow(r))
    if (m0[2] === "/report") return ok(finished(r) ? { ...r.sample.report, run_id: r.id } : { run_id: r.id, report: null })
    if (runNow(r).state !== "AWAITING_APPROVAL") return err(409, "This run isn't waiting for approval.")
    r.decision = m0[2] === "/approve" ? "DONE" : m0[2] === "/reject" ? "REJECTED" : "ROLLED_BACK"
    audit(m0[2].slice(1) === "approve" ? "approved" : m0[2].slice(1) + "ed", { run: r.id })
    return ok(runNow(r))
  }
  if (route === "/verifications" || route === "/evaluations") return ok([])
  if (route === "/audit") return ok(state.audit)
  if (route === "/admin/users") return ok(state.users.map((u) => ({ ...u, disabled: 0 })))
  if (route === "/admin/tokens") return ok([])
  if (route === "/admin/settings") return ok({ separation_of_duties: false, reveal_roles: [] })
  if (route === "/admin/column-tags") return ok(CATALOG.configs[0].tables.flatMap((t) => t.columns.map((c) => ({ table: t.name, column: c.name, sensitive: c.sensitive, key: c.key }))))
  if (route === "/admin/connections") return ok(state.slots.map(describe))
  let m = route.match(/^\/admin\/connections\/(\w+)(\/test)?$/)
  if (m) {
    const s = state.slots.find((x) => x.name === m![1])!
    if (m[2]) return ok(Object.keys(body).length ? testSlot(s, dsnParts(body)) : s.saved ? testSlot(s, s.saved) : { ok: false, message: "Not set yet." })
    const parts = dsnParts(body)
    if (!parts) return err(400, "Fill in the host, database and user, or paste a connection URL.")
    s.saved = parts
    audit("connection_changed", { connection: s.name, ...parts })
    return ok(describe(s))
  }
  if (route === "/admin/endpoints" && method === "GET") return ok({ default_endpoint: state.default_endpoint, endpoints: state.endpoints })
  if (route === "/admin/default-endpoint") { state.default_endpoint = body.name; audit("endpoint_updated", { endpoint: body.name }); return ok({ default_endpoint: body.name }) }
  m = route.match(/^\/admin\/endpoints\/([\w-]+)(\/key|\/test)?$/)
  if (m) {
    const name = m[1]
    if (m[2] === "/key") {
      const ep = state.endpoints[name]
      ep.api_key_env ||= `AMIGO_${name.toUpperCase().replace(/\W/g, "_")}_KEY`
      ep.key_set = true
      audit("endpoint_key_set", { endpoint: name, env: ep.api_key_env })
      return ok({ endpoint: name, api_key_env: ep.api_key_env, key_set: true })
    }
    if (m[2] === "/test") {
      const ep = state.endpoints[name]
      if (ep.api_key_env && !ep.key_set) return ok({ ok: false, message: `The key isn't set yet (${ep.api_key_env}).` })
      state.tested.add(name)
      return ok(ep.supports_tools
        ? { ok: true, message: `${ep.model} answered in 1.4 s and made a tool call (native).` }
        : { ok: true, message: `${ep.model} answered in 2.1 s. It will write transforms as fenced SQL, because tool calls are off for this endpoint.` })
    }
    const b = body as unknown as { base_url: string; model: string; locality: string; supports_tools: boolean; api_key_env?: string }
    state.endpoints[name] = { ...state.endpoints[name], base_url: b.base_url, model: b.model, locality: b.locality, supports_tools: b.supports_tools,
      api_key_env: b.api_key_env ?? state.endpoints[name]?.api_key_env ?? "", key_set: state.endpoints[name]?.key_set ?? false }
    audit("endpoint_updated", { endpoint: name })
    return ok({ endpoint: name })
  }
  return err(404, "Not in this preview.")
}

// ---------------------------------------------------------------- pretend runs
// Two real runs recorded from the stub model (scripts/e2e_server.py), replayed over a few seconds: attempt 1
// submits a planted mistake (customers without an email are dropped), the checker catches it, attempt 2 passes.

type Sample = (typeof samples)["full"]
type Ev = Sample["events"][number]
interface PreviewRun { id: string; kind: "dry" | "full"; sample: Sample; started: number; decision?: string }
const previewRuns: PreviewRun[] = []
const SPAN = { dry: 14_000, full: 24_000 }

function startPreviewRun(kind: "dry" | "full"): PreviewRun {
  const id = "mig-" + Math.random().toString(16).slice(2, 14).padEnd(12, "0")
  // The recordings used the test stub model; show the model chosen on the Setup page instead.
  const ep = state.endpoints[state.default_endpoint]
  const text = JSON.stringify(samples[kind]).replaceAll("amigo-stub-replay", ep.model).replaceAll('"endpoint": "stub"', `"endpoint": "${state.default_endpoint}"`)
    .replaceAll('"endpoint":"stub"', `"endpoint":"${state.default_endpoint}"`).replaceAll('"started_by":"oscar"', `"started_by":"${state.session}"`)
  const r = { id, kind, sample: JSON.parse(text) as Sample, started: Date.now() }
  previewRuns.push(r)
  return r
}
const dueAt = (r: PreviewRun, i: number) => r.started + 400 + (i * SPAN[r.kind]) / r.sample.events.length
const emitted = (r: PreviewRun) => r.sample.events.filter((_, i) => dueAt(r, i) <= Date.now())
const finished = (r: PreviewRun) => emitted(r).length === r.sample.events.length
const startedAt = (r: PreviewRun) => new Date(r.started).toISOString()

function runNow(r: PreviewRun) {
  const done = finished(r)
  const evs = emitted(r)
  const last = evs[evs.length - 1]
  const base = { ...r.sample.run, id: r.id, started_by: state.session, created_at: startedAt(r), config_path: "configs/migration.toml" }
  if (done) return { ...base, state: r.decision ?? r.sample.run.state, updated_at: iso() }
  return { ...base, state: last?.state ?? "PENDING", attempt: last?.attempt ?? 0, transforms: last && last.attempt > 1 ? base.transforms : null,
           wall_seconds: (Date.now() - r.started) / 1000, updated_at: iso() }
}

function runRow(r: PreviewRun) {
  const now = runNow(r)
  const done = finished(r)
  return { ...r.sample.row, ...now, rows_moved: done ? r.sample.row.rows_moved : null, chunks_done: done ? r.sample.row.chunks_done : null,
           checks_passed: done ? r.sample.row.checks_passed : null, config_file: "migration.toml" }
}

function chunksNow(r: PreviewRun) {
  if (finished(r)) return r.sample.chunks
  const evs = emitted(r)
  const seen = new Set<string>()
  const finishedRuns = new Set<string>()
  const updates = new Map<string, string>()
  for (const e of evs as Ev[]) {
    const p = e.payload as Record<string, unknown>
    if (e.type === "engine_run" && typeof p.run_id === "string") seen.add(p.run_id)
    if (e.type === "engine_finished" && typeof p.engine_run_id === "string") finishedRuns.add(p.engine_run_id)
    if (e.type === "chunks") for (const u of (p.updates as { table: string; seq: number; status: string }[]) ?? []) updates.set(`${p.engine_run_id}/${u.table}/${u.seq}`, u.status)
  }
  return r.sample.chunks.filter((c) => seen.has(c.engine_run_id)).map((c) => finishedRuns.has(c.engine_run_id) ? c : {
    ...c, chunks: c.chunks.map((k) => {
      const status = updates.get(`${c.engine_run_id}/${k.table_name}/${k.seq}`)
      return status ? { ...k, status } : { ...k, status: "pending", finished_at: null, failure: null }
    }),
  })
}

/** Stands in for the browser's EventSource on /api/runs/{id}/events: replays the recorded events on their schedule. */
class PreviewEventSource {
  readyState = 1
  onopen: ((e: Event) => void) | null = null
  onerror: ((e: Event) => void) | null = null
  private handlers = new Map<string, ((e: MessageEvent) => void)[]>()
  private timers: ReturnType<typeof setTimeout>[] = []
  constructor(url: string) {
    const m = url.match(/\/runs\/([^/]+)\/events\?after=(\d+)/)
    const r = previewRuns.find((x) => x.id === decodeURIComponent(m?.[1] ?? ""))
    const after = Number(m?.[2] ?? 0)
    setTimeout(() => this.onopen?.(new Event("open")), 0)
    if (!r) { this.timers.push(setTimeout(() => this.fire("end", {}), 10)); return }
    r.sample.events.forEach((e, i) => {
      if (e.id <= after) return
      this.timers.push(setTimeout(() => this.fire(e.type, { ...e, ts: iso() }), Math.max(0, dueAt(r, i) - Date.now())))
    })
    this.timers.push(setTimeout(() => this.fire("end", {}), Math.max(0, dueAt(r, r.sample.events.length) - Date.now())))
  }
  addEventListener(type: string, fn: (e: MessageEvent) => void) { this.handlers.set(type, [...(this.handlers.get(type) ?? []), fn]) }
  close() { this.readyState = 2; this.timers.forEach(clearTimeout) }
  private fire(type: string, data: unknown) {
    if (this.readyState === 2) return
    for (const fn of this.handlers.get(type) ?? []) fn(new MessageEvent(type, { data: JSON.stringify(data) }))
  }
}
;(globalThis as unknown as { EventSource: unknown }).EventSource = PreviewEventSource

/** Answers the app's /api calls from the sample state above, after a short delay like a real server. */
export async function demoFetch(method: string, path: string, body?: unknown): Promise<Response> {
  await new Promise((r) => setTimeout(r, method === "GET" ? 120 : path.endsWith("/test") ? 700 : 300))
  const r = handle(method, path, (body ?? {}) as Record<string, string>)
  return new Response(JSON.stringify(r.body), { status: r.status, headers: { "Content-Type": "application/json" } })
}
