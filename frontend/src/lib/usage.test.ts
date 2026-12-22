import { describe, expect, it } from "vitest"
import { liveUsage } from "./usage"
import type { RunEvent } from "./types"

const call = (inp: number, out: number, cost = 0) =>
  ({ type: "model_call", payload: { input_tokens: inp, output_tokens: out, cached_tokens: 0, cost_usd: cost } }) as unknown as RunEvent

describe("liveUsage", () => {
  it("adds up the model calls while the run row still says 0", () => {
    expect(liveUsage({ tokens: 0, cost_usd: 0 }, [call(7461, 915, 0.01), call(8520, 936, 0.02)])).toEqual({ tokens: 17832, cost: 0.03 })
  })
  it("uses the run's own totals once it has them", () => {
    expect(liveUsage({ tokens: 20000, cost_usd: 0.5 }, [call(100, 10)])).toEqual({ tokens: 20000, cost: 0.5 })
  })
  it("ignores other events", () => {
    expect(liveUsage({ tokens: 0, cost_usd: 0 }, [{ type: "state", payload: {} } as unknown as RunEvent])).toEqual({ tokens: 0, cost: 0 })
  })
})
