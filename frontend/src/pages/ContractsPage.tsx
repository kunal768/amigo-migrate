import { useState } from "react"
import { Link, useNavigate } from "react-router"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { CircleCheck, CircleAlert, Database, FileSearch, Loader2 } from "lucide-react"
import { api, ApiError } from "@/lib/api"
import { useMe } from "@/components/AppShell"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/form"
import { Gate } from "@/components/Gate"
import { useOnboarding } from "@/lib/onboarding"
import { PageHeader } from "@/components/form"
import { DraftForm } from "@/components/DraftForm"
import { Skeleton } from "@/components/ui/skeleton"
import { buttonVariants } from "@/components/ui/button"
import { relativeTime } from "@/lib/format"

interface DraftSummary { name: string; title?: string; tables?: number; open_questions?: number; requested_by?: string | null; requested_at?: string | null; goal?: string | null; endpoint?: string | null; replaces?: boolean; error?: string }
interface DdlPending { name: string; draft: boolean; requested_by: string | null; requested_at: string | null }
interface Endpoints { endpoints: { name: string; locality: string; model: string }[]; default_endpoint: string }
interface Catalog { configs: { name: string; title?: string; error?: string; tables?: unknown[]; approval?: { approved: boolean; approved_by?: string; approved_at?: string; problem?: string; task?: string; ddl_pending?: boolean; ddl_approved_by?: string; ddl_approved_at?: string } }[] }

/** Contracts: draft one from a goal, review drafts, see which contracts are approved. */
export function ContractsPage() {
  const drafts = useQuery({ queryKey: ["drafts"], queryFn: () => api.get<DraftSummary[]>("/drafts") })
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: () => api.get<Catalog>("/catalog") })
  const ddl = useQuery({ queryKey: ["ddl"], queryFn: () => api.get<DdlPending[]>("/ddl") })
  const onboarding = useOnboarding()
  const projectConfig = (onboarding.data?.steps.find((s) => s.id === "describe")?.detail as { config?: string } | undefined)?.config ?? "migration"
  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-6 px-4 py-4">
      <PageHeader title="Contracts" description="A contract is the checker config and the task description. A model drafts it, a person reviews it, an approver approves it, and runs use only an approved contract." />

      <section aria-labelledby="draft-h" className="rounded-lg border border-border bg-card p-4">
        <h2 id="draft-h" className="mb-3 font-semibold">Draft a contract</h2>
        <DraftForm defaultName={projectConfig} />
      </section>

      <section aria-labelledby="drafts-h" data-tour="drafts">
        <h2 id="drafts-h" className="mb-2 font-semibold">Waiting for review</h2>
        {drafts.isLoading && <Skeleton className="h-20" />}
        {drafts.data?.length === 0 && <p className="text-[14px] text-muted-foreground">No drafts. Write a goal above to get one.</p>}
        <ul className="space-y-2">
          {drafts.data?.map((d) => (
            <li key={d.name} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-card p-3">
              <div className="min-w-0">
                <p className="font-mono text-[14px]">{d.name}{d.replaces && <span className="ml-2 font-sans text-[12px] text-muted-foreground">changes the approved {d.name}</span>}</p>
                {d.error ? <p className="text-[13px] text-bad">{d.error}</p> : (
                  <p className="text-[13px] text-muted-foreground">
                    {d.tables} tables · {d.open_questions} open question{d.open_questions === 1 ? "" : "s"}
                    {d.requested_by && <> · asked for by {d.requested_by}{d.requested_at && <> {relativeTime(d.requested_at)}</>}</>}
                    {d.endpoint && <> · drafted by {d.endpoint}</>}
                  </p>
                )}
                {d.goal && <p className="mt-1 line-clamp-2 text-[13px]">{d.goal}</p>}
              </div>
              <Link to={`/contracts/${d.name}`} className={buttonVariants({ size: "sm" })}><FileSearch /> Review</Link>
            </li>
          ))}
        </ul>
      </section>

      {(ddl.data?.length ?? 0) > 0 && (
        <section aria-labelledby="ddl-h" data-testid="ddl-pending">
          <h2 id="ddl-h" className="mb-1 font-semibold">Target DDL</h2>
          <p className="mb-2 text-[13px] text-muted-foreground">
            These contracts load into a target with no tables yet. A model drafts the tables from the approved contract; a person approves them on their own before a run.
          </p>
          <ul className="space-y-2">
            {ddl.data?.map((d) => <DdlItem key={d.name} item={d} />)}
          </ul>
        </section>
      )}

      <section aria-labelledby="contracts-h">
        <h2 id="contracts-h" className="mb-2 font-semibold">Contracts</h2>
        {catalog.isLoading && <Skeleton className="h-20" />}
        <ul className="space-y-2">
          {catalog.data?.configs.map((c) => (
            <li key={c.name} className="flex items-start gap-3 rounded-lg border border-border bg-card p-3">
              {c.approval?.approved ? <CircleCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden /> : <CircleAlert className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />}
              <div className="min-w-0 flex-1">
                <p className="font-mono text-[14px]">{c.name} <span className="font-sans text-[13px] text-muted-foreground">{c.title}</span></p>
                {c.error ? <p className="text-[13px] text-bad">{c.error}</p>
                  : c.approval?.approved
                    ? <p className="text-[13px] text-muted-foreground">Approved by {c.approval.approved_by} {c.approval.approved_at && relativeTime(c.approval.approved_at)}, with tasks/{c.approval.task}.md · {c.tables?.length} tables{c.approval.ddl_approved_by && <> · target DDL approved by {c.approval.ddl_approved_by}{c.approval.ddl_approved_at && <> {relativeTime(c.approval.ddl_approved_at)}</>}</>}</p>
                    : c.approval?.ddl_pending
                      ? <p className="text-[13px]"><span className="font-medium">The contract is approved; its target DDL isn't yet.</span> <span className="text-muted-foreground">Runs wait for both: see Target DDL above.</span></p>
                      : <p className="text-[13px]"><span className="font-medium">Not approved.</span> <span className="text-muted-foreground">{c.approval?.problem}</span></p>}
              </div>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}

function DdlItem({ item }: { item: DdlPending }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const { data: me } = useMe()
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: () => api.get<Endpoints>("/catalog") })
  const [note, setNote] = useState("")
  const [endpoint, setEndpoint] = useState<string | null>(null)
  const ep = endpoint ?? catalog.data?.default_endpoint
  const m = useMutation({
    mutationFn: () => api.post(`/drafts/${item.name}/ddl`, { note, endpoint: ep }),
    onSuccess: () => { toast.success(`Drafted the target DDL of ${item.name}`); qc.invalidateQueries({ queryKey: ["ddl"] }); nav(`/contracts/${item.name}/ddl`) },
    onError: (e) => toast.error(e instanceof ApiError ? [e.message, ...e.errors.slice(0, 3)].join(": ") : "The DDL draft failed"),
  })
  const canDraft = me?.roles.includes("operator")
  return (
    <li className="rounded-lg border border-border bg-card p-3" data-testid={`ddl-${item.name}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex items-center gap-1.5 font-mono text-[14px]"><Database className="size-4 text-muted-foreground" aria-hidden />{item.name}
          <span className="font-sans text-[13px] text-muted-foreground">{item.draft ? <>a DDL draft is waiting for review{item.requested_by && <>, asked for by {item.requested_by}{item.requested_at && <> {relativeTime(item.requested_at)}</>}</>}</> : "the DDL is still to be drafted"}</span>
        </p>
        {item.draft && <Link to={`/contracts/${item.name}/ddl`} className={buttonVariants({ size: "sm" })}><FileSearch /> Review the DDL</Link>}
      </div>
      {!item.draft && (
        <form className="mt-2 grid gap-2 sm:grid-cols-[1fr_14rem_auto] sm:items-end" onSubmit={(e) => { e.preventDefault(); m.mutate() }}>
          <div className="space-y-1">
            <Label htmlFor={`ddl-note-${item.name}`}>Anything the tables should follow (optional)</Label>
            <Input id={`ddl-note-${item.name}`} value={note} maxLength={4000} onChange={(e) => setNote(e.target.value)} placeholder="Emails as citext; money as bigint cents" />
          </div>
          <div className="space-y-1">
            <Label htmlFor={`ddl-endpoint-${item.name}`}>Model endpoint</Label>
            <Select id={`ddl-endpoint-${item.name}`} value={ep ?? ""} onChange={(e) => setEndpoint(e.target.value)}>
              {catalog.data?.endpoints.map((x) => <option key={x.name} value={x.name}>{x.name} · {x.model} · {x.locality}</option>)}
            </Select>
          </div>
          <Gate reason={canDraft ? null : "Drafting needs the operator role."}>
            <Button type="submit" disabled={!canDraft || m.isPending}>{m.isPending && <Loader2 className="animate-spin" />} Draft the DDL</Button>
          </Gate>
        </form>
      )}
    </li>
  )
}
