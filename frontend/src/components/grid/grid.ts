// Pure chunk-grid logic: layout, hit-testing, keyboard moves, summaries.
// Kept free of React and the DOM so it can be unit-tested and stays fast.

export const STATUS = { pending: 0, running: 1, done: 2, failed: 3, error: 4 } as const
export type StatusCode = (typeof STATUS)[keyof typeof STATUS]
export const STATUS_NAMES = ["pending", "running", "done", "failed", "error"] as const

export interface Layout {
  count: number
  cell: number
  gap: number
  cols: number
  rows: number
  width: number
  height: number
}

/** Bigger cells for small runs, smaller ones for 10,000+ chunks. */
export function cellSizeFor(count: number): { cell: number; gap: number } {
  if (count <= 300) return { cell: 14, gap: 3 }
  if (count <= 2000) return { cell: 10, gap: 2 }
  return { cell: 7, gap: 1 }
}

export function layout(count: number, width: number): Layout {
  const { cell, gap } = cellSizeFor(count)
  const pitch = cell + gap
  const cols = Math.max(1, Math.floor((width + gap) / pitch))
  const rows = Math.max(1, Math.ceil(count / cols))
  return { count, cell, gap, cols, rows, width: cols * pitch - gap, height: rows * pitch - gap }
}

export function cellOrigin(i: number, l: Layout): { x: number; y: number } {
  const pitch = l.cell + l.gap
  return { x: (i % l.cols) * pitch, y: Math.floor(i / l.cols) * pitch }
}

/** The chunk under a point, or null in a gap or past the end. */
export function hitTest(x: number, y: number, l: Layout): number | null {
  const pitch = l.cell + l.gap
  if (x < 0 || y < 0) return null
  const col = Math.floor(x / pitch)
  const row = Math.floor(y / pitch)
  if (col >= l.cols || x - col * pitch >= l.cell || y - row * pitch >= l.cell) return null
  const i = row * l.cols + col
  return i < l.count ? i : null
}

export type Move = "left" | "right" | "up" | "down" | "home" | "end"

export function move(i: number, m: Move, l: Layout): number {
  const last = l.count - 1
  switch (m) {
    case "left": return Math.max(0, i - 1)
    case "right": return Math.min(last, i + 1)
    case "up": return i - l.cols >= 0 ? i - l.cols : i
    case "down": return i + l.cols <= last ? i + l.cols : i
    case "home": return 0
    case "end": return last
  }
}

/** Next failed (or errored) chunk after `from`, wrapping around; null if none. */
export function nextFailed(statuses: Uint8Array, from: number, direction: 1 | -1 = 1): number | null {
  const n = statuses.length
  for (let step = 1; step <= n; step++) {
    const i = (((from + direction * step) % n) + n) % n
    if (statuses[i] === STATUS.failed || statuses[i] === STATUS.error) return i
  }
  return null
}

export interface Counts {
  total: number
  pending: number
  running: number
  done: number
  failed: number
  error: number
}

export function countStatuses(statuses: Uint8Array): Counts {
  const c = { total: statuses.length, pending: 0, running: 0, done: 0, failed: 0, error: 0 }
  for (let i = 0; i < statuses.length; i++) c[STATUS_NAMES[statuses[i]]]++
  return c
}

export function summarize(c: Counts): string {
  const parts = [`${c.done.toLocaleString("en-US")} done`]
  if (c.failed + c.error) parts.push(`${(c.failed + c.error).toLocaleString("en-US")} failed`)
  if (c.running) parts.push(`${c.running.toLocaleString("en-US")} running`)
  if (c.pending) parts.push(`${c.pending.toLocaleString("en-US")} pending`)
  return `${parts.join(", ")} of ${c.total.toLocaleString("en-US")}`
}
