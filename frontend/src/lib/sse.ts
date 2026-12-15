import { useEffect, useRef, useState } from "react"
import type { RunEvent } from "./types"

export type StreamStatus = "connecting" | "live" | "reconnecting" | "ended"

// Every event type the server sends (it names events by type).
export const EVENT_TYPES = [
  "run_created", "state", "attempt_finished", "model_call", "tool_call", "malformed_call", "checks_failed",
  "engine_run", "engine_finished", "chunks", "final_check", "context_compacted",
]

type Source = Pick<EventSource, "addEventListener" | "close" | "readyState"> & { onerror: ((e: Event) => void) | null; onopen: ((e: Event) => void) | null }
export type SourceFactory = (url: string) => Source

/**
 * Follows a run's event stream. The browser resends Last-Event-ID when it
 * reconnects on its own; if the connection is closed for good (or the page
 * reloads) we open a new one from the last id we saw (`?after=`). Events are
 * de-duplicated by id, so a reconnect never shows an event twice.
 */
export function followRun(
  runId: string,
  onEvent: (e: RunEvent) => void,
  onStatus: (s: StreamStatus) => void,
  factory: SourceFactory = (url) => new EventSource(url) as unknown as Source,
  backoffMs = (attempt: number) => Math.min(10_000, 500 * 2 ** attempt),
): () => void {
  let lastId = 0
  let source: Source | null = null
  let retries = 0
  let timer: ReturnType<typeof setTimeout> | null = null
  let stopped = false

  const open = () => {
    if (stopped) return
    onStatus(lastId === 0 ? "connecting" : "reconnecting")
    const s = factory(`/api/runs/${encodeURIComponent(runId)}/events?after=${lastId}`)
    source = s
    s.onopen = () => {
      retries = 0
      onStatus("live")
    }
    const handle = (raw: Event) => {
      const msg = raw as MessageEvent
      const event = JSON.parse(msg.data) as RunEvent
      if (event.id <= lastId) return // seen already (replayed after a reconnect)
      lastId = event.id
      onEvent(event)
    }
    for (const t of EVENT_TYPES) s.addEventListener(t, handle)
    s.addEventListener("end", () => {
      s.close()
      onStatus("ended")
    })
    s.onerror = () => {
      if (stopped) return
      // CONNECTING: the browser is retrying itself (and sends Last-Event-ID).
      // CLOSED: it gave up; reopen from the last id after a backoff.
      onStatus("reconnecting")
      if (s.readyState === 2 /* CLOSED */) {
        s.close()
        timer = setTimeout(open, backoffMs(retries++))
      }
    }
  }

  open()
  return () => {
    stopped = true
    if (timer) clearTimeout(timer)
    source?.close()
  }
}

export function useRunEvents(runId: string) {
  const [events, setEvents] = useState<RunEvent[]>([])
  const [status, setStatus] = useState<StreamStatus>("connecting")
  const buffer = useRef<RunEvent[]>([])

  useEffect(() => {
    setEvents([])
    buffer.current = []
    let frame = 0
    const flush = () => {
      frame = 0
      const batch = buffer.current
      buffer.current = []
      setEvents((prev) => prev.concat(batch))
    }
    const stop = followRun(
      runId,
      (e) => {
        buffer.current.push(e) // batch renders: many events can arrive in one frame
        if (!frame) frame = requestAnimationFrame(flush)
      },
      (s) => {
        // "Up to date" must never show before the last events are on screen.
        if (s === "ended" && buffer.current.length) {
          if (frame) cancelAnimationFrame(frame)
          flush()
        }
        setStatus(s)
      },
    )
    return () => {
      stop()
      if (frame) cancelAnimationFrame(frame)
    }
  }, [runId])

  return { events, status }
}
