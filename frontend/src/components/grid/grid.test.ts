import { describe, expect, it } from "vitest"
import { STATUS, cellOrigin, countStatuses, hitTest, layout, move, nextFailed, summarize } from "./grid"

describe("grid layout", () => {
  it("wraps cells to the width and sizes cells by count", () => {
    const l = layout(101, 300)
    expect(l.cell).toBe(14)
    expect(l.cols).toBe(Math.floor((300 + 3) / 17))
    expect(l.rows).toBe(Math.ceil(101 / l.cols))
    expect(layout(10_000, 1000).cell).toBe(7)
  })
  it("hit-tests cells, not gaps or the space after the last cell", () => {
    const l = layout(10, 100)
    const { x, y } = cellOrigin(3, l)
    expect(hitTest(x + 1, y + 1, l)).toBe(3)
    expect(hitTest(x + l.cell + 1, y + 1, l)).toBeNull() // in the gap
    // 10 cells in 6 columns: the second row has 4; its 6th slot is past the last chunk.
    expect(l.cols).toBe(6)
    const past = cellOrigin(11, l)
    expect(hitTest(past.x + 1, past.y + 1, l)).toBeNull()
    expect(hitTest(cellOrigin(9, l).x + 1, cellOrigin(9, l).y + 1, l)).toBe(9)
  })
  it("moves with arrow keys inside the grid", () => {
    const l = layout(25, 5 * 17 - 3) // 5 columns
    expect(l.cols).toBe(5)
    expect(move(0, "left", l)).toBe(0)
    expect(move(4, "right", l)).toBe(5)
    expect(move(7, "up", l)).toBe(2)
    expect(move(22, "down", l)).toBe(22)
    expect(move(3, "end", l)).toBe(24)
  })
})

describe("statuses", () => {
  it("finds the next failed chunk, wrapping, in both directions", () => {
    const s = new Uint8Array([STATUS.done, STATUS.failed, STATUS.done, STATUS.error, STATUS.done])
    expect(nextFailed(s, -1)).toBe(1)
    expect(nextFailed(s, 1)).toBe(3)
    expect(nextFailed(s, 3)).toBe(1)
    expect(nextFailed(s, 1, -1)).toBe(3)
    expect(nextFailed(new Uint8Array([STATUS.done]), 0)).toBeNull()
  })
  it("summarizes counts in words", () => {
    const s = new Uint8Array([...Array(108).fill(STATUS.done), STATUS.failed, STATUS.running, STATUS.running])
    expect(summarize(countStatuses(s))).toBe("108 done, 1 failed, 2 running of 111")
  })
})
