import { describe, expect, it, vi } from "vitest"
import { followRun, type StreamStatus } from "./sse"
import { timelineEvents } from "./timeline"
import type { RunEvent } from "./types"

class FakeSource {
  static all: FakeSource[] = []
  listeners: Record<string, ((e: Event) => void)[]> = {}
  readyState = 0
  onerror: ((e: Event) => void) | null = null
  onopen: ((e: Event) => void) | null = null
  closed = false
  url: string
  constructor(url: string) { this.url = url; FakeSource.all.push(this) }
  addEventListener(t: string, fn: (e: Event) => void) { (this.listeners[t] ??= []).push(fn) }
  close() { this.closed = true; this.readyState = 2 }
  open() { this.readyState = 1; this.onopen?.(new Event("open")) }
  send(type: string, id: number) {
    const data = JSON.stringify({ id, ts: "", state: "PLANNING", attempt: 1, type, payload: {} })
    for (const fn of this.listeners[type] ?? []) fn({ data } as MessageEvent)
  }
  fail(closed: boolean) { this.readyState = closed ? 2 : 0; this.onerror?.(new Event("error")) }
}

describe("followRun", () => {
  it("shows reconnecting, reopens from the last id, and never repeats an event", () => {
    vi.useFakeTimers()
    FakeSource.all = []
    const got: number[] = []
    const statuses: StreamStatus[] = []
    const stop = followRun("mig-1", (e) => got.push(e.id), (s) => statuses.push(s), (url) => new FakeSource(url) as never, () => 100)
    const first = FakeSource.all[0]
    expect(first.url).toBe("/api/runs/mig-1/events?after=0")
    first.open()
    first.send("state", 1)
    first.send("model_call", 2)
    first.fail(false) // the browser retries by itself
    expect(statuses.at(-1)).toBe("reconnecting")
    first.send("model_call", 2) // replayed after its own reconnect: ignored
    first.send("checks_failed", 3)
    first.fail(true) // gave up: we reopen from the last id
    vi.advanceTimersByTime(100)
    const second = FakeSource.all[1]
    expect(second.url).toBe("/api/runs/mig-1/events?after=3")
    second.open()
    expect(statuses.at(-1)).toBe("live")
    second.send("state", 3) // already seen
    second.send("state", 4)
    second.send("end", 0)
    expect(got).toEqual([1, 2, 3, 4])
    expect(statuses.at(-1)).toBe("ended")
    stop()
    vi.useRealTimers()
  })
})

describe("timeline", () => {
  it("never shows chunk events", () => {
    const ev = (type: string, id: number): RunEvent => ({ id, ts: "", state: "LOADING", attempt: 1, type, payload: {} })
    const shown = timelineEvents([ev("state", 1), ev("chunks", 2), ev("engine_run", 3), ev("model_call", 4), ev("tool_call", 5)])
    expect(shown.map((e) => e.type)).toEqual(["state", "model_call"])
  })
})
