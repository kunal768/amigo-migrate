// Verify mode: the checker on its own, against a target another tool loaded.

import { STATUS, type StatusCode } from "@/components/grid/grid"
import type { Report } from "./types"

export type VerifyState = "QUEUED" | "RUNNING" | "PASSED" | "FAILED" | "ERROR"

export interface VerifyChunk {
  seq: number
  lo: number
  hi: number
  status: "pending" | "done" | "failed"
  failed: string[]
}

export interface Verification {
  id: string
  created_at: string
  updated_at: string
  state: VerifyState
  config: string
  db: "target" | "staging"
  target_schema: string
  quarantine_table: string | null
  quarantine_run_id: string | null
  started_by: string | null
  config_hash: string | null
  error: string | null
  interrupted: boolean
  checks_passed: number | null
  checks_total: number | null
  report?: Report | null
  tables?: { table: string; chunks: VerifyChunk[] }[]
  sensitive_columns?: Record<string, string[]>
}

export const isFinal = (s: VerifyState) => s === "PASSED" || s === "FAILED" || s === "ERROR"

export function code(status: VerifyChunk["status"]): StatusCode {
  return status === "done" ? STATUS.done : status === "failed" ? STATUS.failed : STATUS.pending
}

/** Cells whose status changed between two polls, for the grid to redraw. */
export function changed(before: VerifyChunk[] | undefined, after: VerifyChunk[], table: string) {
  const old = new Map((before ?? []).map((c) => [c.seq, c.status]))
  return after.filter((c) => old.get(c.seq) !== c.status).map((c) => ({ table, seq: c.seq, status: code(c.status) }))
}
