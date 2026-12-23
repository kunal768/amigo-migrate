import { useEffect, useState } from "react"
import { Link, useNavigate, useParams } from "react-router"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { ArrowLeft, CircleAlert, CircleHelp, Save, ShieldCheck, Trash2 } from "lucide-react"
import { api, ApiError } from "@/lib/api"
import { useMe } from "@/components/AppShell"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Gate } from "@/components/Gate"
import { Skeleton } from "@/components/ui/skeleton"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { relativeTime } from "@/lib/format"
import { cn } from "@/lib/utils"

type FileKey = "schema_file" | "indexes_file" | "constraints_file"
type Files = Record<FileKey, string>
interface DdlReview {
  name: string
  files: Files
  approved: Files | null
  tables: { name: string; key: string; columns: string[] }[]
  reasons: Record<string, string>
  open_questions: string[]
  contract: { approved_by: string; approved_at: string; target_ddl: Record<FileKey, string> }
  request: { requested_by: string; ts: string; endpoint: string; usage?: { cost_usd?: number } } | null
}

const FILES: { key: FileKey; title: string; holds: string }[] = [
  { key: "schema_file", title: "schema.sql", holds: "Tables with their primary keys, and enum types. Built first, before the load." },
  { key: "indexes_file", title: "indexes.sql", holds: "Secondary indexes, added after the load." },
  { key: "constraints_file", title: "constraints.sql", holds: "Foreign keys and checks, added and validated after the load." },
]

/** The Review screen for a drafted target DDL (an empty target): read and edit the three files, approve. */
export function DdlReviewPage() {
  const { name = "" } = useParams()
  const q = useQuery({ queryKey: ["ddl-draft", name], queryFn: () => api.get<DdlReview>(`/drafts/${name}/ddl`), retry: false })
  if (q.isLoading) return <div className="mx-auto max-w-[1200px] p-4"><Skeleton className="h-64" /></div>
  if (q.isError || !q.data) {
    return (
      <div className="mx-auto max-w-[1200px] space-y-2 p-4">
        <Link to="/contracts" className="text-[13px] text-muted-foreground hover:text-foreground"><ArrowLeft className="mr-1 inline size-3.5" />Contracts</Link>
        <p role="alert">{q.error instanceof ApiError && q.error.status === 404 ? `No DDL draft for ${name}.` : "This DDL draft couldn't be loaded."}</p>
      </div>
    )
  }
  return <DdlReview key={name} data={q.data} />
}

function DdlReview({ data }: { data: DdlReview }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const { data: me } = useMe()
  const [files, setFiles] = useState<Files>(data.files)
  const [dirty, setDirty] = useState(false)
  const [errors, setErrors] = useState<string[]>([])
  const [confirming, setConfirming] = useState(false)
  const editor = !!me && (me.roles.includes("operator") || me.roles.includes("approver"))
  const approver = !!me?.roles.includes("approver")
  const sameUser = data.request?.requested_by === me?.username
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [dirty])

  const failed = (e: unknown) => {
    if (e instanceof ApiError && e.errors.length) setErrors(e.errors)
    toast.error(e instanceof ApiError ? e.message : "Something went wrong")
  }
  const save = useMutation({
    mutationFn: () => api.put<DdlReview>(`/drafts/${data.name}/ddl`, { files }),
    onSuccess: (r) => { toast.success("Saved the DDL draft: it passes its checks"); setDirty(false); setErrors([]); qc.setQueryData(["ddl-draft", data.name], r) },
    onError: failed,
  })
  const discard = useMutation({
    mutationFn: () => api.del(`/drafts/${data.name}/ddl`),
    onSuccess: () => { toast.success(`Discarded the DDL draft of ${data.name}`); qc.invalidateQueries({ queryKey: ["ddl"] }); nav("/contracts") },
    onError: failed,
  })
  const edit = (key: FileKey, value: string) => { setDirty(true); setFiles((f) => ({ ...f, [key]: value })) }

  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-5 px-4 py-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <Link to="/contracts" className="text-[13px] text-muted-foreground hover:text-foreground"><ArrowLeft className="mr-1 inline size-3.5" />Contracts</Link>
          <h1 className="text-lg font-semibold tracking-tight">Review the target DDL of <span className="font-mono">{data.name}</span></h1>
          <p className="text-[13px] text-muted-foreground">
            The target has no tables yet: these statements create them. Drafted from the contract {data.contract.approved_by} approved {relativeTime(data.contract.approved_at)}
            {data.request && <>, for {data.request.requested_by} {relativeTime(data.request.ts)} by {data.request.endpoint}</>}.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Gate reason={!editor ? "Editing a draft needs the operator or approver role." : null}>
            <Button variant="outline" disabled={!editor || discard.isPending} onClick={() => { if (window.confirm(`Discard the DDL draft of ${data.name}?`)) discard.mutate() }}><Trash2 /> Discard</Button>
          </Gate>
          <Gate reason={!editor ? "Editing a draft needs the operator or approver role." : null}>
            <Button variant="outline" disabled={!editor || save.isPending || !dirty} onClick={() => save.mutate()}><Save /> Save</Button>
          </Gate>
          <Gate reason={!approver ? "Approving needs the approver role." : sameUser ? "You asked for this DDL draft; another person approves it." : dirty ? "Save your edits first: approval checks the saved files." : null}>
            <Button disabled={!approver || sameUser || dirty} onClick={() => setConfirming(true)}><ShieldCheck /> Approve</Button>
          </Gate>
        </div>
      </div>

      <section aria-labelledby="ddl-how-h" className="rounded-lg border border-border bg-card p-4 text-[13px]">
        <h2 id="ddl-how-h" className="mb-1 text-[14px] font-semibold">How Amigo uses it</h2>
        <p className="text-muted-foreground">
          Every run builds these files in a fresh shadow schema with the target's write login, never through the model. Before you see them, and on every save,
          they are checked: only CREATE TABLE, CREATE TYPE, CREATE INDEX, ALTER TABLE … ADD CONSTRAINT and COMMENT, unqualified names, and built in a
          scratch schema that is rolled back, to confirm they create exactly the contract's tables, keys and columns. Approving writes them to{" "}
          <span className="font-mono">{data.contract.target_ddl.schema_file.replace(/schema\.sql$/, "")}</span> and records their SHA-256.
        </p>
      </section>

      {errors.length > 0 && (
        <div role="alert" className="rounded-lg border border-bad/30 border-l-4 border-l-bad bg-bad/[0.06] p-3 text-[13px]" data-testid="ddl-errors">
          <p className="font-medium"><CircleAlert className="mr-1 inline size-4" />The DDL doesn't pass its checks</p>
          <ul className="mt-1 list-disc pl-5 font-mono text-[12px]">{errors.map((e) => <li key={e}>{e}</li>)}</ul>
        </div>
      )}

      {data.open_questions.length > 0 && (
        <section aria-labelledby="ddl-questions-h" className="rounded-lg border border-border bg-card p-4">
          <h2 id="ddl-questions-h" className="mb-1 flex items-center gap-1.5 text-[14px] font-semibold"><CircleHelp className="size-4" aria-hidden /> Questions the model raised</h2>
          <p className="mb-2 text-[13px] text-muted-foreground">Answer them by editing the files; the approval records the files, not these questions.</p>
          <ol className="list-decimal space-y-1 pl-5 text-[14px]">{data.open_questions.map((qn) => <li key={qn}>{qn}</li>)}</ol>
        </section>
      )}

      <section aria-labelledby="ddl-tables-h" className="rounded-lg border border-border bg-card p-4" data-testid="ddl-tables">
        <h2 id="ddl-tables-h" className="mb-2 text-[14px] font-semibold">What the contract needs</h2>
        <ul className="grid gap-2 sm:grid-cols-2">
          {data.tables.map((t) => (
            <li key={t.name} className="rounded-md border border-border p-2.5 text-[13px]">
              <p className="font-mono">{t.name} <span className="font-sans text-muted-foreground">key {t.key}</span></p>
              <p className="mt-0.5 font-mono text-[12px] text-muted-foreground">{t.columns.join(", ")}</p>
              {data.reasons[t.name] && <p className="mt-1">{data.reasons[t.name]}</p>}
            </li>
          ))}
        </ul>
      </section>

      {FILES.map((f) => (
        <section key={f.key} aria-labelledby={`${f.key}-h`} className="space-y-2 rounded-lg border border-border bg-card p-4">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id={`${f.key}-h`} className="font-mono text-[14px] font-semibold">{f.title}</h2>
            <p className="text-[12px] text-muted-foreground">{f.holds}</p>
          </div>
          <textarea aria-labelledby={`${f.key}-h`} rows={Math.min(24, Math.max(4, files[f.key].split("\n").length + 1))} value={files[f.key]}
            disabled={!editor} spellCheck={false} onChange={(e) => edit(f.key, e.target.value)}
            className={cn("w-full rounded-lg border border-input bg-transparent px-2.5 py-2 font-mono text-[12.5px] leading-5 outline-none",
              "focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-80 dark:bg-input/30")} />
        </section>
      ))}

      {confirming && <ApproveDdlDialog name={data.name} files={files} onClose={() => setConfirming(false)}
        onError={failed} onDone={() => { setConfirming(false); setDirty(false); qc.invalidateQueries({ queryKey: ["ddl"] }); qc.invalidateQueries({ queryKey: ["catalog"] }); qc.invalidateQueries({ queryKey: ["onboarding"] }); nav("/contracts") }} />}
    </div>
  )
}

function ApproveDdlDialog({ name, files, onClose, onDone, onError }: { name: string; files: Files; onClose: () => void; onDone: () => void; onError: (e: unknown) => void }) {
  const [typed, setTyped] = useState("")
  const m = useMutation({
    mutationFn: () => api.post<{ ddl_sha256: string }>(`/drafts/${name}/ddl/approve`, { files, confirm: typed }),
    onSuccess: (r) => { toast.success(`Approved the target DDL of ${name} (sha256 ${r.ddl_sha256.slice(0, 12)}…)`); onDone() },
    onError: (e) => { onClose(); onError(e) },
  })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent data-testid="approve-ddl-dialog" className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Approve the target DDL</DialogTitle>
          <DialogDescription>
            Writes the three files where the contract {name} names them and records their SHA-256 with your name. Runs build the target from them only while they match.
          </DialogDescription>
        </DialogHeader>
        <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); if (typed === name) m.mutate() }}>
          <Label htmlFor="confirm-ddl">Type the contract name to confirm: <span className="font-mono">{name}</span></Label>
          <Input id="confirm-ddl" autoFocus autoComplete="off" className="font-mono" value={typed} onChange={(e) => setTyped(e.target.value)} />
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={typed !== name || m.isPending}>Approve the DDL</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
