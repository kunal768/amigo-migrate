import { useState } from "react"
import { NavLink, Navigate, Route, Routes } from "react-router"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { Copy, KeyRound, Lock, Plus, Trash2 } from "lucide-react"
import { api, ApiError } from "@/lib/api"
import { useMe } from "@/components/AppShell"
import { PageHeader, Select, Switch } from "@/components/form"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"
import { exactTime, relativeTime } from "@/lib/format"
import { cn } from "@/lib/utils"
import { ScrollRegion } from "@/components/ScrollRegion"
import { changedFields } from "@/lib/changes"

const ROLES = ["viewer", "operator", "approver", "admin"] as const
const ROLE_HELP: Record<string, string> = {
  viewer: "read runs, reports, audit log", operator: "start runs and dry runs, resume",
  approver: "approve, reject, roll back", admin: "users, tokens, endpoints, tags, settings",
}
const fail = (e: unknown) => toast.error(e instanceof ApiError ? e.message : "Something went wrong")

export function AdminPage() {
  const { data: me } = useMe()
  if (me && !me.roles.includes("admin")) return <p className="mx-auto w-full max-w-[1600px] px-4 py-6 text-muted-foreground">Admin needs the admin role.</p>
  const tab = ({ isActive }: { isActive: boolean }) => cn("rounded-md px-2.5 py-1 text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-ring", isActive ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground")
  return (
    <div className="mx-auto w-full max-w-[1600px] space-y-4 px-4 py-4">
      <PageHeader title="Admin" description="Changes are audited. Config edits apply to runs started after them; running runs keep their snapshot." />
      <nav aria-label="Admin sections" className="flex flex-wrap gap-1 border-b border-border pb-2">
        <NavLink to="/admin/users" className={tab}>Users and tokens</NavLink>
        <NavLink to="/admin/endpoints" className={tab}>Endpoints</NavLink>
        <NavLink to="/admin/tags" className={tab}>Column tags</NavLink>
        <NavLink to="/admin/settings" className={tab}>Settings</NavLink>
      </nav>
      <Routes>
        <Route index element={<Navigate to="users" replace />} />
        <Route path="users" element={<UsersTab />} />
        <Route path="endpoints" element={<EndpointsTab />} />
        <Route path="tags" element={<TagsTab />} />
        <Route path="settings" element={<SettingsTab />} />
      </Routes>
    </div>
  )
}

// ---------------------------------------------------------------- users and tokens

interface User { username: string; roles: string[]; disabled: number; created_at: number }
interface Token { id: string; username: string; name: string; created_at: number; expires_at: number | null; last_used_at: number | null; revoked_at: number | null }
const iso = (t: number) => new Date(t * 1000).toISOString()

function UsersTab() {
  const qc = useQueryClient()
  const users = useQuery({ queryKey: ["admin-users"], queryFn: () => api.get<User[]>("/admin/users") })
  const tokens = useQuery({ queryKey: ["admin-tokens"], queryFn: () => api.get<Token[]>("/admin/tokens") })
  const refresh = () => { qc.invalidateQueries({ queryKey: ["admin-users"] }); qc.invalidateQueries({ queryKey: ["admin-tokens"] }) }
  const update = useMutation({
    mutationFn: ({ u, body }: { u: string; body: Partial<{ roles: string[]; disabled: boolean }> }) => api.patch(`/admin/users/${u}`, body),
    onSuccess: () => { refresh(); toast.success("User updated") }, onError: fail,
  })
  const revoke = useMutation({ mutationFn: (id: string) => api.del(`/admin/tokens/${id}`), onSuccess: () => { refresh(); toast.success("Token revoked") }, onError: fail })
  const [creating, setCreating] = useState(false)
  const [tokenFor, setTokenFor] = useState<string | null>(null)
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <section aria-labelledby="users-h" className="rounded-lg border border-border bg-card">
        <header className="flex items-center justify-between border-b border-border px-4 py-2.5">
          <h2 id="users-h" className="font-semibold">Users</h2>
          <Button size="sm" onClick={() => setCreating(true)}><Plus /> New user</Button>
        </header>
        {users.isLoading && <div className="p-4"><Skeleton className="h-32" /></div>}
        <ul className="divide-y divide-border" data-testid="users">
          {users.data?.map((u) => (
            <li key={u.username} className="space-y-2 px-4 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className={cn("font-medium", u.disabled && "text-muted-foreground line-through")}>{u.username}</span>
                <div className="flex items-center gap-2">
                  <Button size="xs" variant="outline" onClick={() => setTokenFor(u.username)} disabled={!!u.disabled}><KeyRound /> New token</Button>
                  <Label htmlFor={`dis-${u.username}`} className="text-[12px] font-normal text-muted-foreground">Active</Label>
                  <Switch id={`dis-${u.username}`} label={`${u.username} active`} checked={!u.disabled} onChange={(v) => update.mutate({ u: u.username, body: { disabled: !v } })} />
                </div>
              </div>
              <fieldset className="flex flex-wrap gap-1.5">
                <legend className="sr-only">Roles for {u.username}</legend>
                {ROLES.map((r) => {
                  const on = u.roles.includes(r)
                  return (
                    <label key={r} title={ROLE_HELP[r]} className={cn("inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2 py-0.5 text-[12px]", on ? "border-primary/50 bg-accent text-accent-foreground" : "border-border text-muted-foreground hover:bg-muted")}>
                      <input type="checkbox" className="accent-[var(--primary)]" checked={on}
                        onChange={() => { const roles = on ? u.roles.filter((x) => x !== r) : [...u.roles, r]; if (roles.length) update.mutate({ u: u.username, body: { roles } }); else toast.error("A user needs at least one role") }} />
                      {r}
                    </label>
                  )
                })}
              </fieldset>
            </li>
          ))}
        </ul>
      </section>
      <section aria-labelledby="tokens-h" className="rounded-lg border border-border bg-card">
        <header className="border-b border-border px-4 py-2.5">
          <h2 id="tokens-h" className="font-semibold">API tokens</h2>
          <p className="text-[12px] text-muted-foreground">For scripts (Authorization: Bearer). Shown once when created; stored only as a hash.</p>
        </header>
        {tokens.data && tokens.data.length === 0 && <p className="p-4 text-muted-foreground">No API tokens yet. Create one from a user.</p>}
        <ul className="divide-y divide-border" data-testid="tokens">
          {tokens.data?.map((t) => (
            <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
              <div className="min-w-0">
                <p><span className="font-medium">{t.name}</span> <span className="text-muted-foreground">· {t.username}</span></p>
                <p className="font-mono text-[11px] text-muted-foreground">
                  {t.id} · created {relativeTime(iso(t.created_at))}{t.last_used_at ? ` · used ${relativeTime(iso(t.last_used_at))}` : " · never used"}
                  {t.expires_at ? ` · expires ${relativeTime(iso(t.expires_at))}` : ""}
                </p>
              </div>
              {t.revoked_at
                ? <span className="text-[12px] text-muted-foreground" title={exactTime(iso(t.revoked_at))}>revoked</span>
                : <Button size="xs" variant="destructive" onClick={() => revoke.mutate(t.id)}><Trash2 /> Revoke</Button>}
            </li>
          ))}
        </ul>
      </section>
      {creating && <NewUserDialog onClose={() => setCreating(false)} onDone={refresh} />}
      {tokenFor && <NewTokenDialog username={tokenFor} onClose={() => setTokenFor(null)} onDone={refresh} />}
    </div>
  )
}

function NewUserDialog({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [roles, setRoles] = useState<string[]>(["viewer"])
  const problem = password.length > 0 && password.length < 12 ? "At least 12 characters." :
    password && password.trim().toLowerCase() === username.trim().toLowerCase() ? "Must not be the username." : null
  const m = useMutation({ mutationFn: () => api.post("/admin/users", { username, password, roles }), onSuccess: () => { toast.success(`Created ${username}`); onDone(); onClose() }, onError: fail })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <DialogHeader><DialogTitle>New user</DialogTitle><DialogDescription>Roles don't include each other: give each person exactly what they need.</DialogDescription></DialogHeader>
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (!problem && roles.length) m.mutate() }}>
          <div className="space-y-1.5"><Label htmlFor="nu-name">Username</Label><Input id="nu-name" autoFocus value={username} onChange={(e) => setUsername(e.target.value)} required /></div>
          <div className="space-y-1.5">
            <Label htmlFor="nu-pw">Password</Label>
            <Input id="nu-pw" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} aria-describedby="nu-pw-help" aria-invalid={!!problem} required />
            <p id="nu-pw-help" className={cn("text-[12px]", problem ? "text-bad" : "text-muted-foreground")}>{problem ?? "At least 12 characters, and not the username."}</p>
          </div>
          <fieldset className="space-y-1">
            <legend className="text-[13px] font-medium">Roles</legend>
            {ROLES.map((r) => (
              <label key={r} className="flex items-center gap-2 text-[13px]">
                <input type="checkbox" className="accent-[var(--primary)]" checked={roles.includes(r)} onChange={(e) => setRoles(e.target.checked ? [...roles, r] : roles.filter((x) => x !== r))} />
                {r} <span className="text-muted-foreground">· {ROLE_HELP[r]}</span>
              </label>
            ))}
          </fieldset>
          <DialogFooter><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" disabled={!username || !password || !!problem || !roles.length || m.isPending}>Create user</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function NewTokenDialog({ username, onClose, onDone }: { username: string; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState("")
  const [days, setDays] = useState("90")
  const [token, setToken] = useState<string | null>(null)
  const m = useMutation({
    mutationFn: () => api.post<{ token: string }>(`/admin/users/${username}/tokens`, { name, expires_in_days: days ? Number(days) : null }),
    onSuccess: (r) => { setToken(r.token); onDone() }, onError: fail,
  })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <DialogHeader><DialogTitle>New API token for {username}</DialogTitle><DialogDescription>It has {username}'s roles. You'll see it once.</DialogDescription></DialogHeader>
        {token ? (
          <div className="space-y-2">
            <p className="text-[13px]">Copy it now; Amigo only keeps a hash.</p>
            <div className="flex gap-2"><Input readOnly value={token} className="font-mono text-[12px]" aria-label="New token" onFocus={(e) => e.currentTarget.select()} />
              <Button type="button" variant="outline" onClick={() => navigator.clipboard?.writeText(token).then(() => toast.success("Copied"), () => undefined)}><Copy /> Copy</Button></div>
            <DialogFooter><Button onClick={onClose}>Done</Button></DialogFooter>
          </div>
        ) : (
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (name) m.mutate() }}>
            <div className="space-y-1.5"><Label htmlFor="tk-name">Name</Label><Input id="tk-name" autoFocus placeholder="nightly-ci" value={name} onChange={(e) => setName(e.target.value)} required /></div>
            <div className="space-y-1.5"><Label htmlFor="tk-days">Expires after (days, empty for never)</Label><Input id="tk-days" type="number" min={1} value={days} onChange={(e) => setDays(e.target.value)} className="w-32 font-mono" /></div>
            <DialogFooter><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" disabled={!name || m.isPending}>Create token</Button></DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}

// ---------------------------------------------------------------- endpoints

interface Endpoint { base_url: string; model: string; api_key_env: string; locality: "internal" | "external"; context_window: number;
  max_output_tokens: number; timeout_seconds: number; supports_tools: boolean; tool_call_format: "native" | "text_json"; supports_strict_schema: boolean;
  supports_prompt_caching: boolean; max_malformed_calls_per_attempt: number; prices: { input: number; cached_input: number; output: number } }

function EndpointsTab() {
  const q = useQuery({ queryKey: ["admin-endpoints"], queryFn: () => api.get<{ default_endpoint: string; endpoints: Record<string, Endpoint> }>("/admin/endpoints") })
  const [editing, setEditing] = useState<string | null>(null)
  return (
    <div className="space-y-3">
      <p className="text-muted-foreground">Stored in the models file. API keys are never stored: an endpoint names the environment variable that holds its key.</p>
      {q.isLoading && <Skeleton className="h-40" />}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        {q.data && Object.entries(q.data.endpoints).map(([name, e]) => (
          <section key={name} className="space-y-2 rounded-lg border border-border bg-card p-4" aria-label={`Endpoint ${name}`}>
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <h2 className="font-mono font-medium">{name}{q.data!.default_endpoint === name && <span className="ml-2 font-sans text-[11px] text-muted-foreground">default</span>}</h2>
                <p className="truncate font-mono text-[12px] text-muted-foreground">{e.model}</p>
              </div>
              <span className={cn("rounded-md border px-1.5 text-[11px]", e.locality === "internal" ? "border-border text-muted-foreground" : "border-warn/50 text-warn")}>{e.locality}</span>
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-[12px]">
              <dt className="text-muted-foreground">URL</dt><dd className="truncate font-mono">{e.base_url}</dd>
              <dt className="text-muted-foreground">Key</dt><dd className="font-mono">{e.api_key_env ? `$${e.api_key_env}` : "none"}</dd>
              <dt className="text-muted-foreground">Context</dt><dd className="font-mono">{e.context_window.toLocaleString("en-US")} tokens</dd>
              <dt className="text-muted-foreground">Mode</dt><dd>{e.supports_tools ? (e.tool_call_format === "text_json" ? "tool calls (read from text)" : "tool calls") : "fenced SQL"}{e.supports_strict_schema ? " · strict" : ""}{e.supports_prompt_caching ? " · caching" : ""}</dd>
              <dt className="text-muted-foreground">Price / M</dt><dd className="font-mono">${e.prices.input} in · ${e.prices.cached_input} cached · ${e.prices.output} out</dd>
            </dl>
            <Button size="sm" variant="outline" onClick={() => setEditing(name)}>Edit</Button>
          </section>
        ))}
      </div>
      {editing && q.data && <EndpointDialog name={editing} e={q.data.endpoints[editing]} onClose={() => setEditing(null)} />}
    </div>
  )
}

function EndpointDialog({ name, e, onClose }: { name: string; e: Endpoint; onClose: () => void }) {
  const qc = useQueryClient()
  const [f, setF] = useState(e)
  const [error, setError] = useState<string | null>(null)
  const set = <K extends keyof Endpoint>(k: K, v: Endpoint[K]) => setF({ ...f, [k]: v })
  const m = useMutation({
    // Send only what changed, so fields the dialog doesn't show (rate limits) are left as they are in the file.
    mutationFn: () => api.put<{ diff: string }>(`/admin/endpoints/${name}`, changedFields(e, f)),
    onSuccess: (r) => { toast.success(r.diff ? "Endpoint saved" : "No changes"); qc.invalidateQueries({ queryKey: ["admin-endpoints"] }); onClose() },
    onError: (err) => setError(err instanceof ApiError ? err.message : "Couldn't save"),
  })
  const text = (k: "base_url" | "model" | "api_key_env", label: string) => (
    <div className="space-y-1"><Label htmlFor={`ep-${k}`}>{label}</Label><Input id={`ep-${k}`} className="font-mono" value={f[k]} onChange={(ev) => set(k, ev.target.value)} /></div>)
  const number = (k: "context_window" | "max_output_tokens" | "timeout_seconds" | "max_malformed_calls_per_attempt", label: string) => (
    <div className="space-y-1"><Label htmlFor={`ep-${k}`}>{label}</Label><Input id={`ep-${k}`} type="number" className="font-mono" value={f[k]} onChange={(ev) => set(k, Number(ev.target.value))} /></div>)
  const flag = (k: "supports_tools" | "supports_strict_schema" | "supports_prompt_caching", label: string) => (
    <div className="flex items-center justify-between gap-2"><Label htmlFor={`ep-${k}`}>{label}</Label><Switch id={`ep-${k}`} label={label} checked={f[k]} onChange={(v) => set(k, v)} /></div>)
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader><DialogTitle className="font-mono">{name}</DialogTitle><DialogDescription>Validated before it's written; the change and a diff go to the audit log.</DialogDescription></DialogHeader>
        <form className="grid gap-3 sm:grid-cols-2" onSubmit={(ev) => { ev.preventDefault(); setError(null); m.mutate() }}>
          <div className="sm:col-span-2">{text("base_url", "Base URL")}</div>
          {text("model", "Model")}
          {text("api_key_env", "Key environment variable")}
          <div className="space-y-1"><Label htmlFor="ep-loc">Locality</Label>
            <Select id="ep-loc" value={f.locality} onChange={(ev) => set("locality", ev.target.value as Endpoint["locality"])}><option value="internal">internal</option><option value="external">external</option></Select></div>
          {number("context_window", "Context window")}
          {number("max_output_tokens", "Max output tokens")}
          {number("timeout_seconds", "Timeout (s)")}
          {number("max_malformed_calls_per_attempt", "Malformed calls per attempt")}
          <div className="space-y-1"><Label htmlFor="ep-tcf">Tool call format</Label>
            <Select id="ep-tcf" value={f.tool_call_format} onChange={(ev) => set("tool_call_format", ev.target.value as Endpoint["tool_call_format"])}><option value="native">native</option><option value="text_json">text_json</option></Select></div>
          <div className="space-y-2 sm:col-span-2">{flag("supports_tools", "Tool calls")}{flag("supports_strict_schema", "Strict schemas")}{flag("supports_prompt_caching", "Prompt caching")}</div>
          {error && <p role="alert" className="rounded-md border border-bad/30 border-l-4 border-l-bad bg-bad/[0.06] p-2 text-[12px] sm:col-span-2">{error}</p>}
          <DialogFooter className="sm:col-span-2"><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" disabled={m.isPending}>Save</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

// ---------------------------------------------------------------- column tags

function TagsTab() {
  const qc = useQueryClient()
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: () => api.get<{ configs: { name: string }[] }>("/catalog") })
  const [config, setConfig] = useState("demo")
  const tags = useQuery({ queryKey: ["tags", config], queryFn: () => api.get<{ table: string; column: string; sensitive: boolean; key: boolean }[]>(`/admin/column-tags?config=${config}`) })
  const m = useMutation({
    mutationFn: (b: { table: string; column: string; sensitive: boolean }) => api.put("/admin/column-tags", { config, ...b }),
    onSuccess: () => { toast.success("Tag saved; it applies to runs started from now on"); qc.invalidateQueries({ queryKey: ["tags", config] }); qc.invalidateQueries({ queryKey: ["catalog"] }) },
    onError: fail,
  })
  const tables = [...new Set(tags.data?.map((t) => t.table) ?? [])]
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1"><Label htmlFor="tag-config">Checker config</Label>
          <Select id="tag-config" value={config} onChange={(e) => setConfig(e.target.value)} className="w-56">{catalog.data?.configs.map((c) => <option key={c.name}>{c.name}</option>)}</Select></div>
        <p className="max-w-2xl pb-1.5 text-[12px] text-muted-foreground"><Lock className="mr-1 inline size-3 text-warn" aria-hidden />A sensitive column's values never reach a model or a person, under any policy; tables with one can only use internal endpoints. Runs already started keep their snapshot.</p>
      </div>
      {tags.isLoading && <Skeleton className="h-40" />}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {tables.map((table) => (
          <section key={table} className="rounded-lg border border-border bg-card" aria-labelledby={`tags-${table}`}>
            <h2 id={`tags-${table}`} className="border-b border-border px-4 py-2.5 font-mono font-medium">{table}</h2>
            <ul className="divide-y divide-border">
              {tags.data?.filter((t) => t.table === table).map((t) => (
                <li key={t.column} className="flex items-center justify-between gap-2 px-4 py-2">
                  <span className="min-w-0">
                    <span className="block font-mono text-[12px]">{t.column}</span>
                    {t.key && <span className="block text-[11px] text-muted-foreground">Key column: can't be tagged, because failures are located by key.</span>}
                  </span>
                  <span className="flex shrink-0 items-center gap-2">
                    <Label htmlFor={`tag-${table}-${t.column}`} className={cn("text-[12px] font-normal whitespace-nowrap", t.sensitive ? "text-warn" : "text-muted-foreground")}>{t.sensitive ? "Sensitive" : "Not sensitive"}</Label>
                    <Switch id={`tag-${table}-${t.column}`} label={`${table}.${t.column} sensitive`} checked={t.sensitive} disabled={t.key || m.isPending}
                      onChange={(v) => m.mutate({ table, column: t.column, sensitive: v })} />
                  </span>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- settings

function SettingsTab() {
  const qc = useQueryClient()
  const settings = useQuery({ queryKey: ["admin-settings"], queryFn: () => api.get<{ separation_of_duties: boolean; reveal_roles: string[] }>("/admin/settings") })
  const conns = useQuery({ queryKey: ["admin-conns"], queryFn: () => api.get<{ name: string; host: string; port: number; database: string; user: string }[]>("/admin/connections") })
  const m = useMutation({
    mutationFn: (v: { separation_of_duties?: boolean; reveal_roles?: string[] }) => api.put("/admin/settings", v),
    onSuccess: () => { toast.success("Setting saved"); qc.invalidateQueries({ queryKey: ["admin-settings"] }); qc.invalidateQueries({ queryKey: ["me"] }) }, onError: fail,
  })
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <section className="space-y-3 rounded-lg border border-border bg-card p-4" aria-labelledby="sod-h">
        <h2 id="sod-h" className="font-semibold">Separation of duties</h2>
        <div className="flex items-start justify-between gap-4">
          <Label htmlFor="sod" className="flex-col items-start gap-0.5 font-normal text-muted-foreground">
            When on, whoever started a run can't approve or reject it; another approver has to.
          </Label>
          {settings.data && <Switch id="sod" label="Separation of duties" checked={settings.data.separation_of_duties} onChange={(v) => m.mutate({ separation_of_duties: v })} />}
        </div>
      </section>
      <section className="space-y-3 rounded-lg border border-border bg-card p-4" aria-labelledby="reveal-h">
        <h2 id="reveal-h" className="font-semibold">Revealing tagged values</h2>
        <p className="text-[13px] text-muted-foreground">
          Roles switched on here can reveal the raw values of tagged columns in one failing sample row at a time. Each reveal is
          recorded in the audit log. Revealed values never reach a model. Off for every role by default.
        </p>
        {settings.data && (
          <div className="grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-4" data-testid="reveal-roles">
            {ROLES.map((role) => {
              const on = settings.data.reveal_roles.includes(role)
              return (
                <div key={role} className="flex items-center justify-between gap-3">
                  <Label htmlFor={`reveal-${role}`} className="font-normal">{role}</Label>
                  <Switch id={`reveal-${role}`} label={`${role} can reveal tagged values`} checked={on}
                    onChange={(v) => m.mutate({ reveal_roles: v ? [...settings.data.reveal_roles, role] : settings.data.reveal_roles.filter((r) => r !== role) })} />
                </div>
              )
            })}
          </div>
        )}
      </section>
      <section className="rounded-lg border border-border bg-card" aria-labelledby="conn-h">
        <header className="border-b border-border px-4 py-2.5">
          <h2 id="conn-h" className="font-semibold">Connections</h2>
          <p className="text-[12px] text-muted-foreground">Read-only here, and never with passwords. Change them in the server's .env and restart.</p>
        </header>
        <ScrollRegion label="Connections"><table className="w-full text-[12px]">
          <thead className="text-left text-muted-foreground"><tr>{["Name", "Host", "Database", "Role"].map((h) => <th key={h} scope="col" className="px-4 py-1.5 font-medium">{h}</th>)}</tr></thead>
          <tbody className="divide-y divide-border font-mono">
            {conns.data?.map((c) => <tr key={c.name}><td className="px-4 py-1.5 font-sans">{c.name}</td><td className="px-4 py-1.5">{c.host}:{c.port}</td><td className="px-4 py-1.5">{c.database}</td><td className="px-4 py-1.5">{c.user}</td></tr>)}
          </tbody>
        </table></ScrollRegion>
      </section>
    </div>
  )
}
