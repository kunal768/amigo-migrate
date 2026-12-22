import type { Run, RunEvent } from "@/lib/types"

/** Tokens and cost so far. The run row has the totals only once the run has finished, so while it runs
    they come from its model_call events, the way the Model panel adds them up. */
export function liveUsage(run: Pick<Run, "tokens" | "cost_usd">, events: RunEvent[]): { tokens: number; cost: number } {
  const calls = events.filter((e) => e.type === "model_call")
  const tokens = calls.reduce((a, e) => a + (e.payload.input_tokens ?? 0) + (e.payload.output_tokens ?? 0), 0)
  const cost = calls.reduce((a, e) => a + (e.payload.cost_usd ?? 0), 0)
  return { tokens: Math.max(run.tokens ?? 0, tokens), cost: Math.max(run.cost_usd ?? 0, cost) }
}
