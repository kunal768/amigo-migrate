import { describe, expect, it } from "vitest"
import { STATUS } from "@/components/grid/grid"
import { changed, code, isFinal, type VerifyChunk } from "./verify"

const chunk = (seq: number, status: VerifyChunk["status"]): VerifyChunk => ({ seq, lo: seq * 10, hi: seq * 10 + 10, status, failed: status === "failed" ? ["row_count"] : [] })

describe("verify helpers", () => {
  it("maps chunk statuses to grid codes", () => {
    expect([code("pending"), code("done"), code("failed")]).toEqual([STATUS.pending, STATUS.done, STATUS.failed])
  })

  it("lists only the cells that changed since the last poll", () => {
    const before = [chunk(0, "done"), chunk(1, "pending"), chunk(2, "pending")]
    const after = [chunk(0, "done"), chunk(1, "failed"), chunk(2, "done")]
    expect(changed(before, after, "orders")).toEqual([
      { table: "orders", seq: 1, status: STATUS.failed },
      { table: "orders", seq: 2, status: STATUS.done },
    ])
    expect(changed(undefined, [chunk(0, "pending")], "orders")).toEqual([{ table: "orders", seq: 0, status: STATUS.pending }])
  })

  it("knows which states are final", () => {
    expect(["QUEUED", "RUNNING", "PASSED", "FAILED", "ERROR"].map((s) => isFinal(s as never))).toEqual([false, false, true, true, true])
  })
})
