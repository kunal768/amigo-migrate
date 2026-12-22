import { AlertCircle, ArrowRight, Bot, CheckCircle2, ChevronRight, CircleDot, Flag, XCircle } from "lucide-react"
import { clockTime, duration, exactTime, num, usd } from "@/lib/format"
import { groupTimeline } from "@/lib/timeline"
import type { RunEvent } from "@/lib/types"
import type { StreamStatus } from "@/lib/sse"
import { cn } from "@/lib/utils"

const STATE_LABEL: Record<string, string> = {
  PLANNING: "Planning: the model writes transforms", SAMPLE_RUN: "Sample run in staging", SAMPLE_CHECK: "Checking the sample",
  LOADING: "Full load into app_next", FINAL_CHECK: "Final check: indexes, foreign keys, all checks",
  AWAITING_APPROVAL: "Waiting for approval", CUTOVER: "Cutover", DONE: "Done: app_next is live",
  FAILED: "Failed", REJECTED: "Rejected", ROLLED_BACK: "Rolled back", SAMPLE_PASSED: "Dry run passed",
}

function line(e: RunEvent): { icon: typeof Flag; tone: string; title: string; detail?: string } {
  const p = e.payload
  switch (e.type) {
    case "run_created":
      return { icon: Flag, tone: "text-muted-foreground", title: "Run created", detail: `${p.endpoint} · ${p.model} · ${p.policy}${p.dry_run ? " · dry run" : ""}` }
    case "state":
      return {
        icon: p.to === "FAILED" ? XCircle : p.to === "DONE" || p.to === "SAMPLE_PASSED" ? CheckCircle2 : ArrowRight,
        tone: p.to === "FAILED" ? "text-bad" : p.to === "AWAITING_APPROVAL" ? "text-warn" : p.to === "DONE" ? "text-ok" : "text-muted-foreground",
        title: STATE_LABEL[p.to] ?? p.to,
        detail: p.reason ? `${p.reason}${p.by ? ` · by ${p.by}` : ""}` : p.by ? `by ${p.by}` : undefined,
      }
    case "model_call":
      return { icon: Bot, tone: "text-muted-foreground", title: `Model call ${p.turn}`, detail: `${p.model || p.endpoint} · ${num(p.input_tokens)} in / ${num(p.output_tokens)} out · ${duration(p.latency_s)}${p.cost_usd ? ` · ${usd(p.cost_usd)}` : ""}` }
    case "malformed_call":
      return { icon: AlertCircle, tone: "text-warn", title: "Unusable answer", detail: `${p.kind ? p.kind.replaceAll("_", " ") + ": " : ""}${p.error}` }
    case "attempt_finished":
      if (p.given) return { icon: CircleDot, tone: "text-muted-foreground", title: "Given transforms (evaluation task)", detail: `${(p.tables ?? []).join(", ")} · the starting point for the model to repair` }
      return p.ok
        ? { icon: CircleDot, tone: "text-info", title: "Transforms submitted", detail: `${(p.tables ?? []).join(", ")} · ${p.model_calls} call${p.model_calls === 1 ? "" : "s"}` }
        : { icon: XCircle, tone: "text-bad", title: "No usable submission", detail: `${p.failure}${p.detail ? `: ${p.detail}` : ""}` }
    case "checks_failed":
      return { icon: XCircle, tone: "text-bad", title: "Checks failed", detail: (p.checks ?? []).join(", ") }
    case "final_check":
      return p.passed
        ? { icon: CheckCircle2, tone: "text-ok", title: "Final check passed", detail: `${p.checks_passed} of ${p.checks_total} checks` }
        : { icon: XCircle, tone: "text-bad", title: "Final check failed", detail: (p.failed ?? []).join(", ") }
    case "history_restored":
      return { icon: ArrowRight, tone: "text-muted-foreground", title: "Resumed with earlier attempts", detail: `the model sees what attempts ${(p.attempts ?? []).map((a: { attempt: number }) => a.attempt).join(", ")} tried and what failed` }
    default:
      return { icon: CircleDot, tone: "text-muted-foreground", title: e.type }
  }
}

function Item({ e }: { e: RunEvent }) {
  const l = line(e)
  const Icon = l.icon
  return (
    <li data-id={e.id} data-type={e.type} className="grid grid-cols-[auto_1fr_auto] items-start gap-x-2 rounded-md px-2 py-1.5 hover:bg-muted/60">
      <Icon className={cn("mt-0.5 size-3.5", l.tone)} aria-hidden />
      <div className="min-w-0">
        <p className="leading-5 text-foreground">{l.title}</p>
        {l.detail && <p className="break-words font-mono text-[11px] leading-4 text-muted-foreground">{l.detail}</p>}
      </div>
      <time dateTime={e.ts} title={exactTime(e.ts)} className="font-mono text-[11px] leading-5 text-muted-foreground tabular-nums">{clockTime(e.ts)}</time>
    </li>
  )
}

const TONE = { ok: "text-ok", bad: "text-bad", info: "text-info" }

export function Timeline({ events, status }: { events: RunEvent[]; status: StreamStatus }) {
  const g = groupTimeline(events)
  const last = g.attempts.length
  return (
    <section aria-labelledby="timeline-h" className="flex min-h-0 flex-col">
      <div className="flex items-center justify-between px-4 pt-3 pb-2">
        <h2 id="timeline-h" className="font-semibold">Timeline</h2>
        <StreamIndicator status={status} />
      </div>
      <div data-testid="timeline" tabIndex={0} aria-label="Run timeline"
           className="min-h-0 flex-1 overflow-y-auto px-2 pb-3 outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset rounded-b-lg">
        <ol className="space-y-0.5">{g.before.map((e) => <Item key={e.id} e={e} />)}</ol>
        {g.attempts.map((a) => (
          <details key={a.attempt} open={a.attempt === last} data-testid={`attempt-${a.attempt}`} className="group my-1 rounded-md border border-border">
            <summary className="flex cursor-pointer list-none items-center gap-1.5 rounded-md px-2 py-1.5 text-[12px] outline-none hover:bg-muted/60 focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
              <ChevronRight className="size-3.5 text-muted-foreground transition-transform group-open:rotate-90 motion-reduce:transition-none" aria-hidden />
              <span className="shrink-0 font-medium whitespace-nowrap text-foreground">Attempt {a.attempt}</span>
              <span className={cn("min-w-0 truncate", TONE[a.outcome.tone])}>· {a.outcome.text}</span>
            </summary>
            <ol className="space-y-0.5 pb-1">{a.events.map((e) => <Item key={e.id} e={e} />)}</ol>
          </details>
        ))}
        <ol className="space-y-0.5">{g.after.map((e) => <Item key={e.id} e={e} />)}</ol>
        {events.length === 0 && <p className="px-2 py-1 text-muted-foreground">Waiting for the first event…</p>}
      </div>
    </section>
  )
}

export function StreamIndicator({ status }: { status: StreamStatus }) {
  const map = {
    connecting: ["Connecting…", "bg-muted-foreground"],
    live: ["Live", "bg-ok animate-pulse motion-reduce:animate-none"],
    reconnecting: ["Reconnecting…", "bg-warn animate-pulse motion-reduce:animate-none"],
    ended: ["Up to date", "bg-muted-foreground"],
  } as const
  const [label, dot] = map[status]
  return (
    <span data-testid="stream-status" data-status={status} role="status" className={cn("inline-flex items-center gap-1.5 text-[11px]", status === "reconnecting" ? "text-warn" : "text-muted-foreground")}>
      <span className={cn("size-1.5 rounded-full", dot)} aria-hidden />
      {label}
    </span>
  )
}
