import type { Run, RunEvent } from "@/lib/types"
import { duration, num, usd } from "@/lib/format"
import { LocalityBadge } from "./badges"
import { ScrollRegion } from "@/components/ScrollRegion"

export function ModelPanel({ run, events }: { run: Run; events: RunEvent[] }) {
  const calls = events.filter((e) => e.type === "model_call")
  const attempts = events.filter((e) => e.type === "attempt_finished")
  const answered = Array.from(new Set(calls.map((c) => c.payload.model).filter(Boolean)))
  const total = attempts.reduce(
    (a, e) => ({ inp: a.inp + e.payload.input_tokens, cached: a.cached + e.payload.cached_tokens, out: a.out + e.payload.output_tokens,
                 lat: a.lat + e.payload.latency_s, cost: a.cost + e.payload.cost_usd }),
    { inp: 0, cached: 0, out: 0, lat: 0, cost: 0 },
  )
  return (
    <section aria-labelledby="model-h" className="rounded-lg border border-border bg-card" data-testid="model-panel">
      <header className="space-y-2 border-b border-border px-4 py-2.5">
        <h2 id="model-h" className="font-semibold">Model</h2>
        <div className="flex flex-wrap items-center gap-2">
          <LocalityBadge locality={run.locality} endpoint={run.endpoint} />
          <span className="text-[12px] text-muted-foreground">{run.use_tools ? "tool calls" : "fenced SQL"}</span>
        </div>
        <p className="text-[12px] text-muted-foreground">
          Answered by <span className="font-mono text-foreground">{answered.length ? answered.join(", ") : run.model ?? "–"}</span>
        </p>
      </header>
      <ScrollRegion label="Model calls per attempt">
        <table className="w-full text-[12px] tabular-nums">
          <thead className="text-left text-muted-foreground">
            <tr>
              <th scope="col" className="px-4 py-1.5 font-medium">Attempt</th>
              <th scope="col" className="px-2 py-1.5 text-right font-medium whitespace-nowrap"><abbr title="Tokens: input / cached input / output" className="no-underline">In / cached / out</abbr></th>
              <th scope="col" className="px-2 py-1.5 text-right font-medium">Latency</th>
              <th scope="col" className="px-4 py-1.5 text-right font-medium">Cost</th>
            </tr>
          </thead>
          <tbody className="font-mono">
            {attempts.map((e) => (
              <tr key={e.id} className="border-t border-border">
                <td className="px-4 py-1.5">
                  <span className="block">#{e.attempt}</span>
                  <span className={"block font-sans text-[11px] " + (e.payload.ok ? "text-muted-foreground" : "text-bad")}>
                    {e.payload.ok
                      ? `${e.payload.model_calls} call${e.payload.model_calls === 1 ? "" : "s"}${e.payload.malformed_calls ? `, ${e.payload.malformed_calls} malformed` : ""}`
                      : e.payload.failure === "malformed" ? `${e.payload.malformed_calls} malformed calls` : String(e.payload.failure).replaceAll("_", " ")}
                  </span>
                </td>
                <td className="px-2 py-1.5 text-right whitespace-nowrap">{num(e.payload.input_tokens)} / {num(e.payload.cached_tokens)} / {num(e.payload.output_tokens)}</td>
                <td className="px-2 py-1.5 text-right">{duration(e.payload.latency_s)}</td>
                <td className="px-4 py-1.5 text-right">{usd(e.payload.cost_usd)}</td>
              </tr>
            ))}
            {attempts.length > 0 && (
              <tr className="border-t border-border font-semibold">
                <td className="px-4 py-1.5 font-sans">Total</td>
                <td className="px-2 py-1.5 text-right whitespace-nowrap">{num(total.inp)} / {num(total.cached)} / {num(total.out)}</td>
                <td className="px-2 py-1.5 text-right">{duration(total.lat)}</td>
                <td className="px-4 py-1.5 text-right">{usd(total.cost)}</td>
              </tr>
            )}
            {attempts.length === 0 && (
              <tr><td colSpan={4} className="px-4 py-3 font-sans text-muted-foreground">No model calls yet.</td></tr>
            )}
          </tbody>
        </table>
      </ScrollRegion>
    </section>
  )
}
