import { Check, Undo2, X } from "lucide-react"
import type { Run, RunEvent, RunState } from "@/lib/types"
import { cn } from "@/lib/utils"

type Status = "done" | "current" | "failed" | "todo" | "rejected" | "rolled_back"
interface Stage { label: string; status: Status; note?: string }

const INDEX: Partial<Record<RunState, number>> = {
  PENDING: 0, PLANNING: 0, SAMPLE_RUN: 1, SAMPLE_CHECK: 1, LOADING: 2, FINAL_CHECK: 3, AWAITING_APPROVAL: 4, CUTOVER: 5,
}

/** Where the run is: Plan → Sample → Load → Final check → Approval → Cutover. */
export function pipelineStages(run: Run, events: RunEvent[]): Stage[] {
  const labels = run.dry_run ? ["Plan", "Sample"] : ["Plan", "Sample", "Load", "Final check", "Approval", "Cutover"]
  const at = (i: number, status: Status) => labels.map((label, j): Stage => ({ label, status: j < i ? "done" : j === i ? status : "todo" }))
  let stages: Stage[]
  switch (run.state) {
    case "DONE":
    case "SAMPLE_PASSED":
      stages = labels.map((label) => ({ label, status: "done" }))
      break
    case "ROLLED_BACK":
      stages = [...labels.map((label): Stage => ({ label, status: "done" })), { label: "Rolled back", status: "rolled_back" }]
      break
    case "REJECTED":
      stages = at(4, "rejected")
      break
    case "FAILED": {
      const lastState = [...events].reverse().find((e) => e.type === "state" && e.payload.to === "FAILED")
      const from = (lastState?.payload.from as RunState | undefined) ?? "PLANNING"
      stages = at(Math.min(INDEX[from] ?? 0, labels.length - 1), "failed")
      break
    }
    default:
      stages = at(Math.min(INDEX[run.state] ?? 0, labels.length - 1), "current")
  }
  const attemptNote = `Attempt ${Math.max(1, run.attempt)} of ${run.max_attempts}`
  stages[0].note = attemptNote
  stages[1].note = attemptNote
  return stages
}

const SR: Record<Status, string> = {
  done: "completed", current: "in progress", failed: "failed", todo: "not started", rejected: "rejected", rolled_back: "rolled back",
}

export function Pipeline({ run, events }: { run: Run; events: RunEvent[] }) {
  const stages = pipelineStages(run, events)
  const focus = stages.findIndex((s) => s.status === "current" || s.status === "failed" || s.status === "rejected")
  const active = focus >= 0 ? focus : stages.length - 1
  return (
    <nav aria-label="Run pipeline" data-testid="pipeline">
      <ol className="flex items-center gap-1 overflow-hidden">
        {stages.map((s, i) => (
          <li key={s.label} aria-current={i === active && s.status !== "done" ? "step" : undefined}
              data-status={s.status} className="flex min-w-0 items-center gap-1">
            {i > 0 && <span className={cn("h-px w-3 shrink-0 sm:w-5", s.status === "todo" ? "bg-border" : "bg-muted-foreground/50")} aria-hidden />}
            <span className={cn(
              "flex h-7 shrink-0 items-center gap-1.5 rounded-full border px-2 text-[12px]",
              s.status === "done" && "border-border text-muted-foreground",
              s.status === "current" && "border-primary/50 bg-accent text-accent-foreground font-medium",
              s.status === "failed" && "border-bad/50 bg-bad/10 text-bad font-medium",
              s.status === "rejected" && "border-border bg-muted text-foreground font-medium",
              s.status === "rolled_back" && "border-warn/50 bg-warn/10 text-warn font-medium",
              s.status === "todo" && "border-dashed border-border text-muted-foreground",
            )}>
              <Marker status={s.status} />
              <span className={cn(i === active ? "inline" : "sr-only sm:not-sr-only sm:inline")}>{s.label}</span>
              {i === active && s.note && (s.status === "current" || s.status === "failed") && (
                <span className="hidden font-normal text-muted-foreground md:inline">· {s.note}</span>
              )}
              <span className="sr-only">: {SR[s.status]}{i === active && s.note ? `, ${s.note}` : ""}</span>
            </span>
          </li>
        ))}
      </ol>
      <p className="mt-1 text-[12px] text-muted-foreground md:hidden" aria-hidden>
        Step {active + 1} of {stages.length}{stages[active]?.note && active <= 1 ? ` · ${stages[active].note}` : ""}
      </p>
    </nav>
  )
}

function Marker({ status }: { status: Status }) {
  if (status === "done") return <Check className="size-3.5 text-ok" aria-hidden />
  if (status === "failed") return <X className="size-3.5" aria-hidden />
  if (status === "rejected") return <X className="size-3.5 text-muted-foreground" aria-hidden />
  if (status === "rolled_back") return <Undo2 className="size-3.5" aria-hidden />
  if (status === "current") return <span className="size-2 rounded-full bg-primary motion-safe:animate-pulse" aria-hidden />
  return <span className="size-2 rounded-full border border-muted-foreground/60" aria-hidden />
}
