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
])

export function timelineEvents(events: RunEvent[]): RunEvent[] {
  return events.filter((e) => TIMELINE_TYPES.has(e.type))
}
