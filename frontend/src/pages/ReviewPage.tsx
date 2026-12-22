import { useEffect, useMemo, useState } from "react"
import { Link, useNavigate, useParams } from "react-router"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { ArrowLeft, Check, CircleHelp, Lock, Pencil, RotateCcw, Save, ShieldCheck, Trash2, X } from "lucide-react"
import { api, ApiError } from "@/lib/api"
import {
  changedFields, diff, editItem, finalContract, isRemoved, pending, removedTags, tagsOf,
  type Contract, type Decision, type DraftReview, type Item, type Status,
} from "@/lib/contract"
import { useMe } from "@/components/AppShell"
import { Button, buttonVariants } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/form"
import { Gate } from "@/components/Gate"
import { Skeleton } from "@/components/ui/skeleton"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { relativeTime } from "@/lib/format"
import { reviewTourSeen, startReviewTour } from "@/lib/tour"
import { cn } from "@/lib/utils"

const STATUS: Record<Status, { label: string; className: string }> = {
  new: { label: "New", className: "bg-primary/10 text-primary" },
  changed: { label: "Changed", className: "bg-warn/15 text-foreground" },
  same: { label: "Unchanged", className: "bg-muted text-muted-foreground" },
  dropped: { label: "Not in the draft", className: "bg-bad/10 text-bad" },
}

const fail = (e: unknown) => toast.error(e instanceof ApiError ? e.message : "Something went wrong")

/** The Review screen: a draft against the approved contract, item by item, grouped by table. */
export function ReviewPage() {
  const { name = "" } = useParams()
  const q = useQuery({ queryKey: ["draft", name], queryFn: () => api.get<DraftReview>(`/drafts/${name}`), retry: false })
  if (q.isLoading) return <div className="mx-auto w-full max-w-[1200px] px-4 py-4"><Skeleton className="h-96" /></div>
  if (q.isError || !q.data) {
    return (
      <div className="mx-auto w-full max-w-[1200px] space-y-3 px-4 py-6">
        <p>There's no draft named <span className="font-mono">{name}</span>. It may have been approved or discarded.</p>
        <Link to="/contracts" className={buttonVariants({ variant: "outline" })}><ArrowLeft /> Contracts</Link>
      </div>
    )
  }
  return <Review key={name} data={q.data} />
}

function Review({ data }: { data: DraftReview }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const { data: me } = useMe()
  const approver = !!me?.roles.includes("approver")
  const editor = approver || !!me?.roles.includes("operator")
  const [work, setWork] = useState<Contract>(data.draft)
  const [decisions, setDecisions] = useState<Record<string, Decision>>({})
  const [answers, setAnswers] = useState<Record<string, string>>(data.answers ?? {})
  const [task, setTask] = useState(data.task)
  const [editing, setEditing] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [dirty, setDirty] = useState(false)

  const items = useMemo(() => diff(work, data.approved), [work, data.approved])
  const final = useMemo(() => finalContract(work, data.approved, decisions), [work, data.approved, decisions])
  const open = pending(items, decisions)
  const lostTags = removedTags(final, data.protected_tags) // shown, and approving lets them go
  const lostDraftTags = removedTags(final, tagsOf(data.draft)) // the only ones a save can lose
  const unanswered = data.open_questions.filter((qn) => !(answers[qn] ?? "").trim())
  const decide = (key: string, d: Decision | undefined) => {
    setDirty(true)
    setDecisions((prev) => {
      const next = { ...prev }
      if (d) next[key] = d
      else delete next[key]
      return next
    })
  }
  const acceptAll = (keys: string[]) => {
    setDirty(true)
    setDecisions((prev) => ({ ...prev, ...Object.fromEntries(keys.filter((k) => !prev[k]).map((k) => [k, "accepted" as Decision])) }))
  }
  useEffect(() => {
    if (reviewTourSeen() || navigator.webdriver) return // browser tests start it from Help
    const t = setTimeout(startReviewTour, 600)
    return () => clearTimeout(t)
  }, [])
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [dirty])

  const body = { contract: final, task, answers }
  const save = useMutation({
    mutationFn: () => api.put<DraftReview>(`/drafts/${data.name}`, body),
    onSuccess: (r) => { toast.success("Saved the draft"); setDirty(false); qc.setQueryData(["draft", data.name], r) },
    onError: fail,
  })
  const discard = useMutation({
    mutationFn: () => api.del(`/drafts/${data.name}`),
    onSuccess: () => { toast.success(`Discarded the draft ${data.name}`); qc.invalidateQueries({ queryKey: ["drafts"] }); nav("/contracts") },
    onError: fail,
  })

  const tables = work.tables.map((t) => t.name)
  for (const i of items) if (i.status === "dropped" && i.kind === "table" && !tables.includes(i.name)) tables.push(i.name)
  const byTable = (t: string) => items.filter((i) => i.table === t || (i.kind === "table" && i.name === t))
  const invariants = items.filter((i) => i.kind === "invariant")
  const sameUser = data.request?.requested_by === me?.username
  const blockers = [
    open.length ? `${open.length} item${open.length === 1 ? "" : "s"} still to accept or remove` : null,
    unanswered.length ? `${unanswered.length} open question${unanswered.length === 1 ? "" : "s"} to answer` : null,
    !task.trim() ? "the task description is empty" : null,
  ].filter(Boolean) as string[]

  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-5 px-4 py-4">
      <div className="flex flex-wrap items-start justify-between gap-3" data-tour="review-header">
        <div className="min-w-0">
          <Link to="/contracts" className="text-[13px] text-muted-foreground hover:text-foreground"><ArrowLeft className="mr-1 inline size-3.5" />Contracts</Link>
          <h1 className="text-lg font-semibold tracking-tight">Review the draft <span className="font-mono">{data.name}</span></h1>
          <p className="text-[13px] text-muted-foreground">
            {!data.approved ? "A new contract: every item is new."
              : data.approval?.approved ? <>Changes to the approved contract (approved by {data.approval.approved_by}).</>
              : <>Changes to the current <span className="font-mono">configs/{data.name}.toml</span>, which isn't approved.</>}
            {data.request && <> Asked for by {data.request.requested_by} {relativeTime(data.request.ts)}, drafted by {data.request.endpoint}.</>}
          </p>
          {data.request?.goal && <p className="mt-1 max-w-3xl rounded-md border border-border bg-card px-2.5 py-1.5 text-[13px]"><span className="text-muted-foreground">Goal: </span>{data.request.goal}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          <Gate reason={!editor ? "Editing a draft needs the operator or approver role." : null}>
            <Button variant="outline" disabled={!editor || discard.isPending} onClick={() => { if (window.confirm(`Discard the draft ${data.name}?`)) discard.mutate() }}><Trash2 /> Discard</Button>
          </Gate>
          <Gate reason={!editor ? "Editing a draft needs the operator or approver role." : !approver && lostDraftTags.length ? "Only an approver can remove a sensitive tag." : null}>
            <Button variant="outline" disabled={!editor || save.isPending || (!approver && lostDraftTags.length > 0)} onClick={() => save.mutate()}><Save /> Save</Button>
          </Gate>
          <Gate reason={!approver ? "Approving needs the approver role." : sameUser ? "You asked for this draft; another person approves it." : blockers.length ? `Before approving: ${blockers.join(", ")}.` : null}>
            <Button data-tour="review-approve" disabled={!approver || sameUser || blockers.length > 0} onClick={() => setConfirming(true)}><ShieldCheck /> Approve</Button>
          </Gate>
        </div>
      </div>

      <div role="status" data-testid="review-progress" data-tour="review-progress" className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border border-border bg-card px-3 py-2 text-[13px]">
        <span><span className="font-medium tabular-nums">{items.length - open.length}</span> of <span className="tabular-nums">{items.length}</span> items decided</span>
        <span><span className="font-medium tabular-nums">{data.open_questions.length - unanswered.length}</span> of {data.open_questions.length} questions answered</span>
        {lostTags.length > 0 && <span className="text-warn"><Lock className="mr-1 inline size-3.5" />Removes the sensitive tag on {lostTags.join(", ")}{approver ? "" : " (needs an approver)"}</span>}
      </div>

      {data.open_questions.length > 0 && (
        <section aria-labelledby="questions-h" className="space-y-3 rounded-lg border border-border bg-card p-4" data-tour="review-questions">
          <h2 id="questions-h" className="flex items-center gap-2 font-semibold"><CircleHelp className="size-4" aria-hidden /> Open questions</h2>
          <p className="text-[13px] text-muted-foreground">The model couldn't tell these from the schemas and the profile. Your answers are kept with the approval; change the items or the task below to match them.</p>
          <ol className="space-y-3">
            {data.open_questions.map((qn, i) => (
              <li key={qn} className="space-y-1.5">
                <Label htmlFor={`answer-${i}`} className="block text-[14px] font-normal leading-snug">{i + 1}. {qn}</Label>
                <textarea id={`answer-${i}`} rows={2} value={answers[qn] ?? ""} disabled={!editor}
                  onChange={(e) => { setDirty(true); setAnswers((a) => ({ ...a, [qn]: e.target.value })) }}
                  className="w-full rounded-lg border border-input bg-transparent px-2.5 py-1.5 text-[13px] outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/30" />
              </li>
            ))}
          </ol>
        </section>
      )}

      <div className="space-y-4" data-tour="review-tables">
        {tables.map((t) => {
          const group = byTable(t)
          const head = group.find((i) => i.kind === "table")!
          const removed = isRemoved(head, decisions)
          return (
            <section key={t} aria-labelledby={`table-${t}`} className={cn("rounded-lg border border-border bg-card", removed && "opacity-60")} data-testid={`review-table-${t}`}>
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
                <div className="min-w-0">
                  <h2 id={`table-${t}`} className="font-mono text-[14px] font-semibold">{String(head.value.source_table)} → {t}</h2>
                  {typeof head.value.why === "string" && head.value.why && <p className="text-[12px] text-muted-foreground">{head.value.why}</p>}
                </div>
                {editor && (
                  <div className="flex gap-1.5">
                    {!removed && <Button size="sm" variant="outline" onClick={() => acceptAll(group.filter((i) => !isRemoved(i, decisions)).map((i) => i.key))}><Check /> Accept table</Button>}
                    {removed
                      ? <Button size="sm" variant="ghost" onClick={() => decide(head.key, undefined)}><RotateCcw /> Keep table</Button>
                      : <Button size="sm" variant="ghost" onClick={() => decide(head.key, "removed")}><X /> Remove table</Button>}
                  </div>
                )}
              </header>
              <ul className="divide-y divide-border">
                {group.map((item) => (
                  <ItemRow key={item.key} item={item} decisions={decisions} editor={editor} approver={approver}
                    protectedTag={item.kind === "column" && data.protected_tags.includes(`${item.table}.${item.name}`)}
                    editing={editing === item.key} onEdit={() => setEditing(editing === item.key ? null : item.key)}
                    onDecide={(d) => decide(item.key, d)}
                    onSave={(v) => { setWork((w) => editItem(w, item.key, v)); decide(item.key, "accepted"); setEditing(null) }} />
                ))}
              </ul>
            </section>
          )
        })}
      </div>

      {invariants.length > 0 && (
        <section aria-labelledby="invariants-h" className="rounded-lg border border-border bg-card">
          <h2 id="invariants-h" className="border-b border-border px-4 py-2.5 font-semibold">Invariants</h2>
          <ul className="divide-y divide-border">
            {invariants.map((item) => (
              <ItemRow key={item.key} item={item} decisions={decisions} editor={editor} approver={approver} protectedTag={false}
                editing={editing === item.key} onEdit={() => setEditing(editing === item.key ? null : item.key)}
                onDecide={(d) => decide(item.key, d)}
                onSave={(v) => { setWork((w) => editItem(w, item.key, v)); decide(item.key, "accepted"); setEditing(null) }} />
            ))}
          </ul>
        </section>
      )}

      <section aria-labelledby="task-h" className="space-y-2 rounded-lg border border-border bg-card p-4" data-tour="review-task">
        <h2 id="task-h" className="font-semibold">Task description</h2>
        <p className="text-[13px] text-muted-foreground">The only part of the contract the transform model sees. Every rule the checker checks should be here in plain words; mapping expressions never are.</p>
        <textarea aria-labelledby="task-h" rows={12} value={task} disabled={!editor} onChange={(e) => { setDirty(true); setTask(e.target.value) }}
          className="w-full rounded-lg border border-input bg-transparent px-2.5 py-2 font-mono text-[13px] outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/30" />
        {data.approved_task !== null && data.approved_task !== task && (
          <details className="text-[13px]">
            <summary className="cursor-pointer text-muted-foreground">The approved task description</summary>
            <pre className="mt-2 max-h-64 overflow-auto rounded-md bg-muted p-2 font-mono text-[12px] whitespace-pre-wrap">{data.approved_task}</pre>
          </details>
        )}
      </section>

      {confirming && (
        <ApproveDialog name={data.name} body={body} lostTags={lostTags} onClose={() => setConfirming(false)}
          onDone={() => { setDirty(false); qc.invalidateQueries(); nav("/contracts") }} />
      )}
    </div>
  )
}

function ItemRow({ item, decisions, editor, approver, protectedTag, editing, onEdit, onDecide, onSave }: {
  item: Item; decisions: Record<string, Decision>; editor: boolean; approver: boolean; protectedTag: boolean; editing: boolean
  onEdit: () => void; onDecide: (d: Decision | undefined) => void; onSave: (v: Record<string, unknown>) => void
}) {
  const removed = isRemoved(item, decisions)
  const decision = decisions[item.key]
  const why = typeof item.value.why === "string" ? item.value.why : ""
  const changed = item.status === "changed" ? changedFields(item) : []
  const label = item.kind === "table" ? "Table settings" : item.kind === "quarantine" ? `Quarantine: ${item.name.replaceAll("_", " ")}` : item.name
  const cannotRemove = protectedTag && !approver
  return (
    <li className={cn("px-4 py-2.5", removed && "bg-muted/40")} data-testid={`item-${item.key}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 text-[13px]">
            <span className={cn("rounded px-1.5 py-0.5 text-[11px] font-medium", STATUS[item.status].className)}>{STATUS[item.status].label}</span>
            <span className={cn("font-mono font-medium", removed && "line-through")}>{label}</span>
            {item.kind === "column" && <span className="text-[12px] text-muted-foreground">{String(item.value.type)}</span>}
            {item.value.sensitive === true && <span className="inline-flex items-center gap-1 text-[12px] text-warn"><Lock className="size-3" aria-hidden />sensitive</span>}
            {decision === "accepted" && !removed && <span className="inline-flex items-center gap-1 text-[12px] text-ok"><Check className="size-3" aria-hidden />accepted</span>}
            {removed && <span className="text-[12px] text-muted-foreground">removed</span>}
          </p>
          {why && <p className="mt-0.5 text-[12px] text-muted-foreground">{why}</p>}
          {!editing && <Fields item={item} changed={changed} />}
        </div>
        {editor && !editing && (
          <div className="flex shrink-0 gap-1">
            {removed || decision === "accepted"
              ? <Button size="xs" variant="ghost" onClick={() => onDecide(undefined)} aria-label={`Undo for ${label}`}><RotateCcw /> Undo</Button>
              : <>
                <Button size="xs" variant="outline" onClick={() => onDecide("accepted")} aria-label={`${item.status === "dropped" ? "Keep" : "Accept"} ${label}`}><Check /> {item.status === "dropped" ? "Keep" : "Accept"}</Button>
                {item.kind !== "table" && item.status !== "dropped" && <Button size="xs" variant="ghost" onClick={onEdit} aria-label={`Edit ${label}`}><Pencil /> Edit</Button>}
                {item.kind !== "table" && (
                  <Gate reason={cannotRemove ? "Only an approver can remove a column tagged sensitive." : null}>
                    <Button size="xs" variant="ghost" disabled={cannotRemove} onClick={() => onDecide("removed")} aria-label={`Remove ${label}`}><X /> Remove</Button>
                  </Gate>
                )}
              </>}
          </div>
        )}
      </div>
      {editing && <Editor item={item} protectedTag={protectedTag} approver={approver} onCancel={onEdit} onSave={onSave} />}
    </li>
  )
}

const SHOWN: Record<string, string[]> = {
  table: ["source_table", "key", "sample", "chunk_rows"],
  column: ["source", "target", "scale"],
  quarantine: ["orphan_condition"],
  invariant: ["description", "target", "source", "expected"],
}

function Fields({ item, changed }: { item: Item; changed: string[] }) {
  const keys = SHOWN[item.kind].filter((k) => item.value[k] !== undefined && item.value[k] !== null && !(item.kind === "column" && k === "scale" && item.value.type !== "numeric"))
  return (
    <dl className="mt-1 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-[12px]">
      {keys.map((k) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k.replaceAll("_", " ")}</dt>
          <dd className="min-w-0 font-mono break-words">
            {changed.includes(k) && item.approved?.[k] !== undefined && <span className="mr-2 text-bad line-through" title="approved">{String(item.approved[k])}</span>}
            <span className={cn(changed.includes(k) && "rounded bg-warn/15 px-0.5")}>{String(item.value[k])}</span>
          </dd>
        </div>
      ))}
      {changed.filter((k) => !keys.includes(k)).map((k) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k.replaceAll("_", " ")}</dt>
          <dd className="font-mono"><span className="mr-2 text-bad line-through">{String(item.approved?.[k] ?? "unset")}</span><span className="rounded bg-warn/15 px-0.5">{String(item.value[k] ?? "unset")}</span></dd>
        </div>
      ))}
    </dl>
  )
}

const EDITABLE: Record<string, { key: string; label: string; kind: "sql" | "text" | "type" | "number" | "bool" }[]> = {
  column: [
    { key: "type", label: "Type", kind: "type" }, { key: "source", label: "Source expression (alias s)", kind: "sql" },
    { key: "target", label: "Target expression (alias t)", kind: "sql" }, { key: "scale", label: "Scale (numeric only)", kind: "number" },
    { key: "sensitive", label: "Sensitive: its values never reach a model", kind: "bool" },
  ],
  quarantine: [{ key: "reason", label: "Reason", kind: "text" }, { key: "orphan_condition", label: "Quarantine when (SQL over the source alias s)", kind: "sql" }],
  invariant: [
    { key: "description", label: "Description", kind: "text" }, { key: "target", label: "Target query", kind: "sql" },
    { key: "source", label: "Source query (or leave empty and give an expected value)", kind: "sql" }, { key: "expected", label: "Expected value", kind: "text" },
  ],
}

function Editor({ item, protectedTag, approver, onCancel, onSave }: { item: Item; protectedTag: boolean; approver: boolean; onCancel: () => void; onSave: (v: Record<string, unknown>) => void }) {
  const [v, setV] = useState<Record<string, unknown>>(() => ({ ...item.value }))
  const set = (k: string, x: unknown) => setV((p) => ({ ...p, [k]: x }))
  const id = (k: string) => `edit-${item.key}-${k}`.replaceAll(".", "-")
  return (
    <form className="mt-2 space-y-2 rounded-md border border-border p-3" aria-label={`Edit ${item.name}`}
      onSubmit={(e) => {
        e.preventDefault()
        const out: Record<string, unknown> = {}
        for (const f of EDITABLE[item.kind]) {
          const x = v[f.key]
          out[f.key] = f.kind === "number" ? (x === "" || x === undefined ? undefined : Number(x))
            : f.key === "source" && item.kind === "invariant" && !x ? null
            : f.key === "expected" ? (x === "" || x === undefined || x === null ? null : (Number.isNaN(Number(x)) ? x : Number(x))) : x
        }
        onSave(out)
      }}>
      {EDITABLE[item.kind].map((f) => (
        <div key={f.key} className="space-y-1">
          {f.kind === "bool" ? (
            <label className="flex items-center gap-2 text-[13px]">
              <input id={id(f.key)} type="checkbox" checked={v[f.key] === true} disabled={protectedTag && !approver && v[f.key] === true}
                onChange={(e) => set(f.key, e.target.checked)} className="accent-[var(--primary)]" />
              {f.label}{protectedTag && !approver && <span className="text-[12px] text-muted-foreground">(only an approver can remove this tag)</span>}
            </label>
          ) : (
            <>
              <Label htmlFor={id(f.key)} className="text-[12px]">{f.label}</Label>
              {f.kind === "type" ? (
                <Select id={id(f.key)} value={String(v[f.key] ?? "text")} onChange={(e) => set(f.key, e.target.value)}>
                  {["text", "int", "numeric", "timestamp"].map((t) => <option key={t}>{t}</option>)}
                </Select>
              ) : f.kind === "sql" ? (
                <textarea id={id(f.key)} rows={f.key === "target" || f.key === "source" ? 3 : 2} value={String(v[f.key] ?? "")} onChange={(e) => set(f.key, e.target.value)}
                  className="w-full rounded-lg border border-input bg-transparent px-2.5 py-1.5 font-mono text-[12px] outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/30" />
              ) : (
                <Input id={id(f.key)} type={f.kind === "number" ? "number" : "text"} value={v[f.key] === undefined || v[f.key] === null ? "" : String(v[f.key])} onChange={(e) => set(f.key, e.target.value)} />
              )}
            </>
          )}
        </div>
      ))}
      <div className="flex gap-2">
        <Button type="submit" size="sm"><Check /> Save this item</Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  )
}

function ApproveDialog({ name, body, lostTags, onClose, onDone }: { name: string; body: object; lostTags: string[]; onClose: () => void; onDone: () => void }) {
  const [typed, setTyped] = useState("")
  const m = useMutation({
    mutationFn: () => api.post<{ config_sha256: string }>(`/drafts/${name}/approve`, { ...body, confirm: typed }),
    onSuccess: (r) => { toast.success(`Approved ${name} (sha256 ${r.config_sha256.slice(0, 12)}…)`); onDone() },
    onError: fail,
  })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent data-testid="approve-contract-dialog" className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Approve the contract</DialogTitle>
          <DialogDescription>
            Writes configs/{name}.toml and tasks/{name}.md and records their SHA-256 with your name. Runs use this contract only while the files match.
            {lostTags.length > 0 && <> It removes the sensitive tag on {lostTags.join(", ")}; that is recorded in the audit log.</>}
          </DialogDescription>
        </DialogHeader>
        <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); if (typed === name) m.mutate() }}>
          <Label htmlFor="confirm-contract">Type the contract name to confirm: <span className="font-mono">{name}</span></Label>
          <Input id="confirm-contract" autoFocus autoComplete="off" className="font-mono" value={typed} onChange={(e) => setTyped(e.target.value)} />
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={typed !== name || m.isPending}>Approve the contract</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
