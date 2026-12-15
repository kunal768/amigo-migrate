const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" })

export function relativeTime(iso: string, now = Date.now()): string {
  const seconds = Math.round((new Date(iso).getTime() - now) / 1000)
  const abs = Math.abs(seconds)
  if (abs < 45) return rtf.format(seconds, "second")
  if (abs < 2700) return rtf.format(Math.round(seconds / 60), "minute")
  if (abs < 64800) return rtf.format(Math.round(seconds / 3600), "hour")
  return rtf.format(Math.round(seconds / 86400), "day")
}

export function exactTime(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "medium" })
}

export function clockTime(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour12: false })
}

export const num = (n: number | null | undefined) => (n == null ? "–" : n.toLocaleString("en-US"))

export function duration(seconds: number | null | undefined): string {
  if (seconds == null) return "–"
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`
  if (seconds < 60) return `${seconds.toFixed(1)} s`
  const m = Math.floor(seconds / 60)
  return `${m} min ${Math.round(seconds - m * 60)} s`
}

export function usd(n: number | null | undefined): string {
  if (n == null) return "–"
  if (n === 0) return "$0"
  return n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`
}

export function keyRange(r: { lo: number; hi: number } | null | undefined): string {
  if (!r) return "whole table"
  const fmt = (v: number) => (Math.abs(v) >= 9e18 ? (v < 0 ? "−∞" : "+∞") : v.toLocaleString("en-US"))
  return `[${fmt(r.lo)}, ${fmt(r.hi)})`
}
