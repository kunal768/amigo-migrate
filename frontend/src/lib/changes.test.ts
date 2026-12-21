import { describe, expect, it } from "vitest"

import { changedFields } from "./changes"

describe("changedFields", () => {
  const before = { model: "m", timeout_seconds: 300, tokens_per_minute: null as number | null, prices: { input: 0, output: 0 } }

  it("is empty when nothing changed", () => {
    expect(changedFields(before, { ...before, prices: { ...before.prices } })).toEqual({})
  })

  it("keeps only the edited fields, nested objects whole", () => {
    expect(changedFields(before, { ...before, timeout_seconds: 120, prices: { input: 1, output: 0 } }))
      .toEqual({ timeout_seconds: 120, prices: { input: 1, output: 0 } })
  })
})
