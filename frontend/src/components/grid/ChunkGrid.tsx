import { useCallback, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type Ref } from "react"
import { useTheme } from "@/lib/theme"
import {
  STATUS, cellOrigin, countStatuses, hitTest, layout, move, nextFailed,
  type Layout, type Move, type StatusCode,
} from "./grid"

export interface GridChunk {
  table: string
  seq: number
  lo: number
  hi: number
}

export interface ChunkGridHandle {
  /** Apply status changes; only the affected cells are redrawn, once per frame. */
  apply(updates: { table: string; seq: number; status: StatusCode }[]): void
}

interface Props {
  table: string
  chunks: GridChunk[] // ordered by seq
  initial: StatusCode[]
  onOpen: (chunk: GridChunk) => void
  handle?: Ref<ChunkGridHandle>
  onCounts?: (table: string, counts: ReturnType<typeof countStatuses>) => void
}

const KEYS: Record<string, Move> = {
  ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down", Home: "home", End: "end",
}

function colors() {
  const css = getComputedStyle(document.documentElement)
  const v = (n: string) => css.getPropertyValue(n).trim()
  return {
    pending: v("--cell-pending"), done: v("--cell-done"), running: v("--cell-running"),
    failed: v("--cell-failed"), mark: v("--cell-mark"), markDark: v("--cell-mark-dark"), ring: v("--ring"),
    bg: v("--card"),
  }
}

const fillOf = (status: number, c: ReturnType<typeof colors>) =>
  status === STATUS.done ? c.done : status === STATUS.running ? c.running : status >= STATUS.failed ? c.failed : c.pending

/** One cell: color plus a shape, so status never depends on color alone. `clean` skips clearing
    the cell's background (a full repaint has just filled it). */
function drawCell(ctx: CanvasRenderingContext2D, x: number, y: number, s: number, status: number,
                  c: ReturnType<typeof colors>, clean = false) {
  if (!clean) {
    ctx.clearRect(x - 1, y - 1, s + 2, s + 2)
    ctx.fillStyle = c.bg
    ctx.fillRect(x - 1, y - 1, s + 2, s + 2)
  }
  ctx.fillStyle = fillOf(status, c)
  ctx.fillRect(x, y, s, s)
  if (status === STATUS.failed) { // hatching
    ctx.save()
    ctx.beginPath()
    ctx.rect(x, y, s, s)
    ctx.clip()
    ctx.strokeStyle = c.mark
    ctx.lineWidth = Math.max(1, s / 7)
    for (let d = -s; d < s; d += Math.max(3, s / 2.5)) {
      ctx.beginPath()
      ctx.moveTo(x + d, y + s)
      ctx.lineTo(x + d + s, y)
      ctx.stroke()
    }
    ctx.restore()
  } else if (status === STATUS.error) { // a cross
    ctx.strokeStyle = c.mark
    ctx.lineWidth = Math.max(1, s / 6)
    const p = s * 0.25
    ctx.beginPath()
    ctx.moveTo(x + p, y + p); ctx.lineTo(x + s - p, y + s - p)
    ctx.moveTo(x + s - p, y + p); ctx.lineTo(x + p, y + s - p)
    ctx.stroke()
  } else if (status === STATUS.running) { // a dot
    ctx.fillStyle = c.markDark
    ctx.beginPath()
    ctx.arc(x + s / 2, y + s / 2, Math.max(1, s / 5), 0, Math.PI * 2)
    ctx.fill()
  }
}

export function ChunkGrid({ table, chunks, initial, onOpen, handle, onCounts }: Props) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const statuses = useRef<Uint8Array>(new Uint8Array(initial))
  const dirty = useRef<Set<number>>(new Set())
  const frame = useRef(0)
  const [width, setWidth] = useState(0)
  const [focus, setFocus] = useState<number | null>(null)
  const [focused, setFocused] = useState(false)
  const [hover, setHover] = useState<number | null>(null)
  const [announce, setAnnounce] = useState("")
  const theme = useTheme()
  const index = useMemo(() => new Map(chunks.map((c, i) => [c.seq, i])), [chunks])
  const lay: Layout = useMemo(() => layout(chunks.length, width || 300), [chunks.length, width])
  const layRef = useRef(lay)
  layRef.current = lay

  // Statuses reset when the chunk list changes (another engine run selected).
  useEffect(() => {
    statuses.current = new Uint8Array(initial)
    onCounts?.(table, countStatuses(statuses.current))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chunks])

  // Measure before the browser paints, so the first paint already has the grid (no extra frame
  // waiting for the ResizeObserver's first callback).
  useLayoutEffect(() => {
    if (wrapRef.current) setWidth(Math.floor(wrapRef.current.getBoundingClientRect().width))
  }, [])

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const paintAll = useCallback(() => {
    const canvas = canvasRef.current
    if (!canvas || !width) return
    const l = layRef.current
    const dpr = window.devicePixelRatio || 1
    canvas.width = Math.ceil(l.width * dpr)
    canvas.height = Math.ceil(l.height * dpr)
    canvas.style.width = `${l.width}px`
    canvas.style.height = `${l.height}px`
    const ctx = canvas.getContext("2d")!
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    const c = colors()
    ctx.fillStyle = c.bg
    ctx.fillRect(0, 0, l.width, l.height)
    // Plain cells grouped by color (one fillStyle each), then the marked ones on top.
    const s = statuses.current
    const byFill = new Map<string, number[]>()
    for (let i = 0; i < l.count; i++) {
      const f = fillOf(s[i], c)
      const list = byFill.get(f)
      if (list) list.push(i)
      else byFill.set(f, [i])
    }
    for (const [fill, cells] of byFill) {
      ctx.fillStyle = fill
      for (const i of cells) {
        const { x, y } = cellOrigin(i, l)
        ctx.fillRect(x, y, l.cell, l.cell)
      }
    }
    for (let i = 0; i < l.count; i++) {
      if (s[i] === STATUS.done || s[i] === STATUS.pending) continue
      const { x, y } = cellOrigin(i, l)
      drawCell(ctx, x, y, l.cell, s[i], c, true)
    }
    dirty.current.clear()
    performance.mark(`amigo-grid-painted-${table}`)
  }, [width, table])

  const drawFocus = useCallback((i: number | null, on: boolean) => {
    const ctx = canvasRef.current?.getContext("2d")
    if (!ctx || i == null) return
    const l = layRef.current
    const { x, y } = cellOrigin(i, l)
    const c = colors()
    drawCell(ctx, x, y, l.cell, statuses.current[i], c)
    if (on) {
      ctx.strokeStyle = c.ring
      ctx.lineWidth = 2
      ctx.strokeRect(x - 0.5, y - 0.5, l.cell + 1, l.cell + 1)
    }
  }, [])

  const paintDirty = useCallback(() => {
    frame.current = 0
    const ctx = canvasRef.current?.getContext("2d")
    if (!ctx) return
    const l = layRef.current
    const c = colors()
    for (const i of dirty.current) {
      const { x, y } = cellOrigin(i, l)
      drawCell(ctx, x, y, l.cell, statuses.current[i], c)
    }
    dirty.current.clear()
    if (focused) drawFocus(focus, true)
  }, [drawFocus, focus, focused])

  useEffect(paintAll, [paintAll, theme, chunks])
  useEffect(() => { if (focused) drawFocus(focus, true) }, [focus, focused, drawFocus, width, theme])

  // Counts for the summary, recomputed at most every 500 ms.
  const lastCounts = useRef(0)
  const pushCounts = useCallback(() => {
    const now = performance.now()
    if (now - lastCounts.current < 500) return
    lastCounts.current = now
    onCounts?.(table, countStatuses(statuses.current))
  }, [onCounts, table])

  useImperativeHandle(handle, () => ({
    apply(updates) {
      let changed = false
      for (const u of updates) {
        if (u.table !== table) continue
        const i = index.get(u.seq)
        if (i === undefined || statuses.current[i] === u.status) continue
        statuses.current[i] = u.status
        dirty.current.add(i)
        changed = true
      }
      if (changed) {
        if (!frame.current) frame.current = requestAnimationFrame(paintDirty)
        pushCounts()
      }
    },
  }), [table, index, paintDirty, pushCounts])

  // Make sure the final counts land even when updates stop inside a throttle window.
  useEffect(() => {
    const t = setInterval(() => onCounts?.(table, countStatuses(statuses.current)), 1000)
    return () => clearInterval(t)
  }, [onCounts, table])

  const describe = (i: number) => {
    const ch = chunks[i]
    const st = ["pending", "running", "done", "failed", "error (SQL)"][statuses.current[i]]
    return `${table} chunk ${ch.seq + 1} of ${chunks.length}, keys ${ch.lo.toLocaleString("en-US")} to ${ch.hi.toLocaleString("en-US")}: ${st}`
  }

  const go = (i: number | null) => {
    if (i == null) return
    if (focused) drawFocus(focus, false)
    setFocus(i)
    setAnnounce(describe(i))
    const { y } = cellOrigin(i, layRef.current)
    const scroller = wrapRef.current?.parentElement
    if (scroller && (y < scroller.scrollTop || y > scroller.scrollTop + scroller.clientHeight - 20)) {
      scroller.scrollTop = Math.max(0, y - scroller.clientHeight / 2)
    }
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    const current = focus ?? 0
    if (KEYS[e.key]) {
      e.preventDefault()
      go(move(current, KEYS[e.key], layRef.current))
    } else if (e.key === "f" || e.key === "F") {
      e.preventDefault()
      const n = nextFailed(statuses.current, focus ?? -1, e.shiftKey ? -1 : 1)
      if (n == null) setAnnounce(`No failed chunks in ${table}`)
      else go(n)
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault()
      onOpen(chunks[current])
    }
  }

  const pointer = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    return hitTest(e.clientX - rect.left, e.clientY - rect.top, layRef.current)
  }

  return (
    <div ref={wrapRef} className="relative w-full">
      <canvas
        ref={canvasRef}
        tabIndex={0}
        role="application"
        aria-roledescription="chunk grid"
        aria-label={`${table}: ${chunks.length.toLocaleString("en-US")} chunks. Arrow keys move, F jumps to the next failed chunk, Shift+F to the previous, Enter opens details.`}
        data-testid={`chunk-grid-${table}`}
        data-focus-seq={focus == null ? "" : chunks[focus]?.seq}
        className="block outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card cursor-pointer"
        onKeyDown={onKeyDown}
        onFocus={() => { setFocused(true); if (focus == null) go(0) }}
        onBlur={() => { setFocused(false); drawFocus(focus, false) }}
        onMouseMove={(e) => setHover(pointer(e))}
        onMouseLeave={() => setHover(null)}
        onClick={(e) => {
          const i = pointer(e)
          if (i != null) { setFocus(i); onOpen(chunks[i]) }
        }}
      />
      {hover != null && (
        <div
          className="pointer-events-none absolute z-10 rounded-md bg-foreground px-2 py-1 font-mono text-[11px] text-background shadow"
          style={{ left: Math.min(cellOrigin(hover, lay).x + lay.cell + 6, Math.max(0, lay.width - 220)), top: cellOrigin(hover, lay).y - 4 }}
        >
          {describe(hover)}
        </div>
      )}
      <div className="sr-only" aria-live="polite" aria-atomic="true">{announce}</div>
    </div>
  )
}
