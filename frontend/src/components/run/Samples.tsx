import { SensitiveValue } from "./badges"
import type { Failure, Sample } from "@/lib/types"
import { keyRange, num } from "@/lib/format"

/** Sample rows from a failed check: source next to target, only differing columns. */
export function SampleTable({ samples, sensitive }: { samples: Sample[]; sensitive: string[] }) {
  if (!samples.length) return null
  return (
    <div className="space-y-2">
      {samples.map((s, i) => {
        const cols = Array.from(new Set([...Object.keys(s.source ?? {}), ...Object.keys(s.target ?? {})]))
        const differ = cols.filter((c) => !s.source || !s.target || JSON.stringify(s.source[c]) !== JSON.stringify(s.target[c]))
        return (
          <table key={i} className="w-full table-fixed border-collapse overflow-hidden rounded-md border border-border text-[12px]">
            <caption className="caption-top py-1 text-left font-mono text-[11px] text-muted-foreground">
              key {num(s.key)}{!s.target ? " · missing in the target" : !s.source ? " · not in the source" : ""}
            </caption>
            <thead>
              <tr className="bg-muted text-left text-muted-foreground">
                <th scope="col" className="w-28 px-2 py-1 font-medium">column</th>
                <th scope="col" className="px-2 py-1 font-medium">source</th>
                <th scope="col" className="px-2 py-1 font-medium">target</th>
              </tr>
            </thead>
            <tbody>
              {(differ.length ? differ : cols).map((c) => (
                <tr key={c} className="border-t border-border align-top">
                  <th scope="row" className="px-2 py-1 text-left font-mono font-normal text-muted-foreground">{c}</th>
                  {[s.source, s.target].map((side, j) => (
                    <td key={j} className="px-2 py-1 font-mono break-words">
                      {side == null ? <span className="text-muted-foreground italic">no row</span>
                        : sensitive.includes(c) ? <SensitiveValue value={side[c]} />
                        : <Value v={side[c]} />}
                    </td>
                  ))}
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

export function FailureDetails({ name, f, sensitive }: { name: string; f: Failure; sensitive: string[] }) {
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
      <SampleTable samples={f.samples ?? []} sensitive={sensitive} />
    </div>
  )
}
