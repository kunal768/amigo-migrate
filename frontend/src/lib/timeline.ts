import type { RunEvent } from "./types"

// The timeline shows state changes, attempts, model calls and failures, never chunk events.
export const TIMELINE_TYPES = new Set([
  "run_created",
  "state",
  "attempt_finished",
  "model_call",
  "malformed_call",
  "checks_failed",
  "final_check",
  "history_restored",
])

export function timelineEvents(events: RunEvent[]): RunEvent[] {
  return events.filter((e) => TIMELINE_TYPES.has(e.type))
}

/** States that belong to an attempt; everything else (approval, cutover, the end) is run-level. */
const ATTEMPT_STATES = new Set(["PLANNING", "SAMPLE_RUN", "SAMPLE_CHECK", "LOADING", "FINAL_CHECK"])

export interface AttemptGroup {
  attempt: number
  events: RunEvent[]
  outcome: { tone: "ok" | "bad" | "info"; text: string }
}

export interface GroupedTimeline {
  before: RunEvent[] // run created
  attempts: AttemptGroup[]
  after: RunEvent[] // approval, cutover, rollback, the final state
}

/** Groups the timeline by attempt. A transition into PLANNING opens the next attempt. */
export function groupTimeline(events: RunEvent[]): GroupedTimeline {
  const out: GroupedTimeline = { before: [], attempts: [], after: [] }
  let current: AttemptGroup | null = null
  for (const e of timelineEvents(events)) {
    const opensAttempt = e.type === "state" && e.payload.to === "PLANNING"
    const inAttempt = e.type !== "run_created" && (e.type !== "state" || ATTEMPT_STATES.has(e.payload.to))
    if (opensAttempt) {
      current = { attempt: out.attempts.length + 1, events: [], outcome: { tone: "info", text: "in progress" } }
      out.attempts.push(current)
    }
    if (!inAttempt) {
      ;(current ? out.after : out.before).push(e)
    } else if (current) {
      current.events.push(e)
    } else {
      out.before.push(e)
    }
  }
  for (const g of out.attempts) g.outcome = outcomeOf(g, out.after)
  return out
}

function outcomeOf(g: AttemptGroup, after: RunEvent[]): AttemptGroup["outcome"] {
  const failedChecks = g.events.find((e) => e.type === "checks_failed")
  if (failedChecks) return { tone: "bad", text: `failed: ${(failedChecks.payload.checks as string[]).join(", ")}` }
  const unusable = g.events.find((e) => e.type === "attempt_finished" && !e.payload.ok)
  if (unusable) return { tone: "bad", text: `no usable answer: ${String(unusable.payload.failure).replaceAll("_", " ")}` }
  const final = g.events.find((e) => e.type === "final_check")
  if (final?.payload.passed) return { tone: "ok", text: `passed all ${final.payload.checks_total} checks` }
  if (after.some((e) => e.type === "state" && e.payload.to === "SAMPLE_PASSED")) return { tone: "ok", text: "sample passed" }
  if (after.some((e) => e.type === "state" && e.payload.to === "FAILED")) return { tone: "bad", text: "failed" }
  return { tone: "info", text: "in progress" }
}
