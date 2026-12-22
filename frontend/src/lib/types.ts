// Shapes returned by the Amigo API (/api). Values of tagged columns arrive
// already replaced by descriptions; the UI never sees them raw.

export type RunState =
  | "PENDING" | "PLANNING" | "SAMPLE_RUN" | "SAMPLE_CHECK" | "LOADING" | "FINAL_CHECK"
  | "AWAITING_APPROVAL" | "CUTOVER" | "DONE" | "FAILED" | "REJECTED" | "ROLLED_BACK" | "SAMPLE_PASSED"

export type Policy = "masked" | "schema_only" | "raw"

export interface Me {
  username: string
  roles: string[]
  via: "session" | "token"
  can_reveal: boolean // an admin allowed one of this user's roles to reveal tagged values
  settings: { separation_of_duties: boolean }
}

export interface Run {
  id: string
  state: RunState
  attempt: number
  max_attempts: number
  endpoint: string
  locality: "internal" | "external"
  policy: Policy
  use_tools: number
  dry_run: number
  sabotage: number
  model: string | null
  config_name: string | null
  config_file: string
  config_hash: string
  started_by: string | null
  created_at: string
  updated_at: string
  tokens: number
  cost_usd: number
  wall_seconds: number
  failure_reason: string | null
  failure_detail: string | null
  load_run_id: string | null
  sample_run_ids: string[]
  sensitive_columns: Record<string, string[]>
  interrupted: boolean
  budgets: { max_tokens: number; max_cost_usd: number; max_wall_seconds: number } | null
}

export interface RunEvent {
  id: number
  ts: string
  state: RunState
  attempt: number
  type: string
  payload: Record<string, any>
}

export type ChunkStatus = "pending" | "running" | "done" | "failed" | "error"

export interface Sample {
  key: number
  source: Record<string, unknown> | null
  target: Record<string, unknown> | null
}

export interface Failure {
  key_range: { lo: number; hi: number } | null
  message: string
  source_value?: unknown
  target_value?: unknown
  samples?: Sample[]
  missing_from_quarantine?: number[]
  wrongly_quarantined?: number[]
}

export interface ChunkRow {
  table_name: string
  seq: number
  lo: number
  hi: number
  status: ChunkStatus
  source_rows: number | null
  loaded_rows: number | null
  rejected_rows: number | null
  source_hash: string | null
  target_hash: string | null
  worker: string | null
  finished_at: string | null
  error: string | null
  failure: Record<string, Failure> | null
}

export interface EngineRunChunks {
  engine_run_id: string
  db: "staging" | "target"
  mode: "sample" | "full"
  chunks: ChunkRow[]
}

export interface CheckResult {
  name: string
  kind: string
  table: string | null
  description: string
  passed: boolean
  chunks_checked: number | null
  chunks_failed: number | null
  source_value: unknown
  target_value: unknown
  failures: Failure[]
  failures_not_shown: number
}

export interface Report {
  passed: boolean
  checks_passed: number
  checks_total: number
  checks: CheckResult[]
}

/** One sample row's raw tagged values, from a reveal (only for roles an admin allowed; audited). */
export interface Revealed {
  key: number
  table: string
  columns: string[]
  source: Record<string, unknown> | null
  target: Record<string, unknown> | null
}
