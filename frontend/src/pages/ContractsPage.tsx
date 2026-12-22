import { Link } from "react-router"
import { useQuery } from "@tanstack/react-query"
import { CircleCheck, CircleAlert, FileSearch } from "lucide-react"
import { api } from "@/lib/api"
import { useOnboarding } from "@/lib/onboarding"
import { PageHeader } from "@/components/form"
import { DraftForm } from "@/components/DraftForm"
import { Skeleton } from "@/components/ui/skeleton"
import { buttonVariants } from "@/components/ui/button"
import { relativeTime } from "@/lib/format"

interface DraftSummary { name: string; title?: string; tables?: number; open_questions?: number; requested_by?: string | null; requested_at?: string | null; goal?: string | null; endpoint?: string | null; replaces?: boolean; error?: string }
interface Catalog { configs: { name: string; title?: string; error?: string; tables?: unknown[]; approval?: { approved: boolean; approved_by?: string; approved_at?: string; problem?: string; task?: string } }[] }

/** Contracts: draft one from a goal, review drafts, see which contracts are approved. */
export function ContractsPage() {
  const drafts = useQuery({ queryKey: ["drafts"], queryFn: () => api.get<DraftSummary[]>("/drafts") })
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: () => api.get<Catalog>("/catalog") })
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

      <section aria-labelledby="contracts-h">
        <h2 id="contracts-h" className="mb-2 font-semibold">Contracts</h2>
        {catalog.isLoading && <Skeleton className="h-20" />}
        <ul className="space-y-2">
          {catalog.data?.configs.map((c) => (
            <li key={c.name} className="flex flex-wrap items-start gap-3 rounded-lg border border-border bg-card p-3">
              {c.approval?.approved ? <CircleCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden /> : <CircleAlert className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />}
              <div className="min-w-0">
                <p className="font-mono text-[14px]">{c.name} <span className="font-sans text-[13px] text-muted-foreground">{c.title}</span></p>
                {c.error ? <p className="text-[13px] text-bad">{c.error}</p>
                  : c.approval?.approved
                    ? <p className="text-[13px] text-muted-foreground">Approved by {c.approval.approved_by} {c.approval.approved_at && relativeTime(c.approval.approved_at)}, with tasks/{c.approval.task}.md · {c.tables?.length} tables</p>
                    : <p className="text-[13px]"><span className="font-medium">Not approved.</span> <span className="text-muted-foreground">{c.approval?.problem}</span></p>}
              </div>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}
