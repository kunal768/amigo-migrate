// Model evaluations (amigo eval): how well an endpoint wrote transforms on the evaluation suite.

export type EvalState = "RUNNING" | "FINISHED" | "INTERRUPTED"
export type Outcome = "passed" | "failed" | "unavailable"

export interface EvalSummary {
  runs: number
  counted: number
  passed: number
  pass_rate: number | null
  first_attempt_passes: number
  mean_attempts_when_passed: number | null
  tokens: { input: number; output: number }
  cost_usd: number
  cost_per_pass_usd: number | null
  wall_seconds: number
  unavailable: number
}

export interface EvalRun {
  index: number
  run_id: string
  outcome: Outcome
  attempts: number
  attempt_results: { attempt: number; failure: string | null; failed_checks: string[] }[]
  tokens: { input: number; output: number }
  cost_usd: number
  wall_seconds: number
  failure_reason: string | null
  given_first_attempt: boolean
}

export interface EvalTask {
  name: string
  description: string
  covers: string[]
  kind: "write" | "repair"
  summary: EvalSummary
  runs: EvalRun[]
}

export interface Evaluation {
  id: string
  state: EvalState
  suite: string
  endpoint: string
  model: string
  mode: "tools" | "fenced"
  started_by: string | null
  created_at: string
  updated_at: string
  summary: EvalSummary | null
  complete: boolean
  repeat: number | null
  tasks: number | EvalTask[]
}

/** "7 of 8 (88%)", or a dash when no run counted. */
export function passRate(s: EvalSummary | null | undefined): string {
  if (!s || s.counted === 0 || s.pass_rate == null) return "–"
  return `${s.passed} of ${s.counted} (${Math.round(s.pass_rate * 100)}%)`
}

export function meanAttempts(s: EvalSummary | null | undefined): string {
  return s?.mean_attempts_when_passed == null ? "–" : s.mean_attempts_when_passed.toFixed(1)
}

export const totalTokens = (s: { tokens: { input: number; output: number } }) => s.tokens.input + s.tokens.output

/** How a finished evaluation reads in a badge: interrupted or still running says so first. */
export function stateLabel(e: Pick<Evaluation, "state" | "complete">): { label: string; tone: "ok" | "warn" | "muted" } {
  if (e.state === "RUNNING") return { label: "Running", tone: "muted" }
  if (e.state === "INTERRUPTED" || !e.complete) return { label: "Interrupted", tone: "warn" }
  return { label: "Finished", tone: "ok" }
}
