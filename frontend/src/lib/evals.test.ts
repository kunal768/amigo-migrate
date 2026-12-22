import { describe, expect, it } from "vitest"
import { meanAttempts, passRate, stateLabel, totalTokens, type EvalSummary } from "./evals"

const summary = (over: Partial<EvalSummary> = {}): EvalSummary => ({
  runs: 9, counted: 8, passed: 7, pass_rate: 0.875, first_attempt_passes: 5, mean_attempts_when_passed: 1.4285,
  tokens: { input: 1000, output: 250 }, cost_usd: 0.01, cost_per_pass_usd: 0.0014, wall_seconds: 12, unavailable: 1, ...over,
})

describe("evaluation helpers", () => {
  it("shows the pass rate over the runs that counted", () => {
    expect(passRate(summary())).toBe("7 of 8 (88%)")
    expect(passRate(summary({ counted: 0, passed: 0, pass_rate: null }))).toBe("–")
    expect(passRate(null)).toBe("–")
  })

  it("rounds mean attempts and adds up tokens", () => {
    expect(meanAttempts(summary())).toBe("1.4")
    expect(meanAttempts(summary({ mean_attempts_when_passed: null }))).toBe("–")
    expect(totalTokens(summary())).toBe(1250)
  })

  it("labels a finished evaluation that didn't run every task as interrupted", () => {
    expect(stateLabel({ state: "FINISHED", complete: true }).label).toBe("Finished")
    expect(stateLabel({ state: "FINISHED", complete: false }).label).toBe("Interrupted")
    expect(stateLabel({ state: "INTERRUPTED", complete: false }).tone).toBe("warn")
    expect(stateLabel({ state: "RUNNING", complete: false }).label).toBe("Running")
  })
})
