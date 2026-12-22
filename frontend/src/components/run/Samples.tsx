import { useState } from "react"
import { Eye } from "lucide-react"
import { SensitiveValue } from "./badges"
import { ApiError } from "@/lib/api"
import type { Failure, Revealed, Sample } from "@/lib/types"
import { keyRange, num } from "@/lib/format"

/** Asks the server for one sample row's raw tagged values (audited). Absent when the user can't reveal. */
export type RevealFn = (key: number) => Promise<Revealed>

/** Sample rows from a failed check: source next to target, only differing columns. */
export function SampleTable({ samples, sensitive, reveal }: { samples: Sample[]; sensitive: string[]; reveal?: RevealFn }) {
  const [revealed, setRevealed] = useState<Record<number, Revealed>>({})
  const [error, setError] = useState<string | null>(null)
  if (!samples.length) return null
  return (
    <div className="space-y-2">
      {error && <p role="alert" className="text-[12px] text-bad">{error}</p>}
      {samples.map((s, i) => {
        const cols = Array.from(new Set([...Object.keys(s.source ?? {}), ...Object.keys(s.target ?? {})]))
        const differ = cols.filter((c) => !s.source || !s.target || JSON.stringify(s.source[c]) !== JSON.stringify(s.target[c]))
        const shown = differ.length ? differ : cols
        const open = revealed[s.key]
        const canReveal = !!reveal && !open && shown.some((c) => sensitive.includes(c))
        return (
          <table key={i} className="w-full table-fixed border-collapse overflow-hidden rounded-md border border-border text-[12px]">
            <caption className="caption-top py-1 text-left font-mono text-[11px] text-muted-foreground">
              <span className="flex flex-wrap items-center justify-between gap-2">
                <span>key {num(s.key)}{!s.target ? " · missing in the target" : !s.source ? " · not in the source" : ""}{open ? " · tagged values revealed (recorded in the audit log)" : ""}</span>
                {canReveal && (
                  <button type="button" data-testid="reveal-sample"
                    className="inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 font-sans text-[11px] text-foreground outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
                    onClick={async () => {
                      setError(null)
                      try { const r = await reveal(s.key); setRevealed((m) => ({ ...m, [s.key]: r })) } catch (e) {
                        setError(e instanceof ApiError ? e.message : "Couldn't reveal the values")
                      }
                    }}>
                    <Eye className="size-3" aria-hidden /> Reveal tagged values
                  </button>
                )}
              </span>
            </caption>
            <thead>
              <tr className="bg-muted text-left text-muted-foreground">
                <th scope="col" className="w-28 px-2 py-1 font-medium">column</th>
                <th scope="col" className="px-2 py-1 font-medium">source</th>
                <th scope="col" className="px-2 py-1 font-medium">target</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((c) => (
                <tr key={c} className="border-t border-border align-top">
                  <th scope="row" className="px-2 py-1 text-left font-mono font-normal text-muted-foreground">{c}</th>
                  {[s.source, s.target].map((side, j) => {
                    const raw = open?.[j === 0 ? "source" : "target"]
                    return (
                      <td key={j} className="px-2 py-1 font-mono break-words">
                        {side == null ? <span className="text-muted-foreground italic">no row</span>
                          : sensitive.includes(c) && raw && c in raw ? <span data-testid="revealed-value" className="rounded bg-warn-soft px-1"><Value v={raw[c]} /></span>
                          : sensitive.includes(c) ? <SensitiveValue value={side[c]} />
                          : <Value v={side[c]} />}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        )
      })}
    </div>
  )
}

function Value({ v }: { v: unknown }) {
  if (v === null || v === undefined) return <span className="text-muted-foreground">NULL</span>
  return <span>{typeof v === "string" ? JSON.stringify(v) : String(v)}</span>
}

export function FailureDetails({ name, f, sensitive, reveal }: { name: string; f: Failure; sensitive: string[]; reveal?: RevealFn }) {
  return (
    <div className="space-y-2 rounded-md border border-border p-3">
      <p className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-mono text-[12px] font-medium">{name}</span>
        <span className="font-mono text-[11px] text-muted-foreground">keys {keyRange(f.key_range)}</span>
      </p>
      <p className="text-muted-foreground">{f.message}</p>
      {f.source_value != null && typeof f.source_value !== "string" && (
        <p className="font-mono text-[12px]">source {String(f.source_value)} · target {String(f.target_value)}</p>
      )}
      {!!f.missing_from_quarantine?.length && (
        <p className="font-mono text-[12px]">not quarantined: {f.missing_from_quarantine.slice(0, 10).join(", ")}</p>
      )}
      {!!f.wrongly_quarantined?.length && (
        <p className="font-mono text-[12px]">wrongly quarantined: {f.wrongly_quarantined.slice(0, 10).join(", ")}</p>
      )}
      <SampleTable samples={f.samples ?? []} sensitive={sensitive} reveal={reveal} />
    </div>
  )
}
