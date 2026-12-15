import { AlertTriangle } from "lucide-react"
import { describeFailure } from "@/lib/failures"
import type { Run } from "@/lib/types"

export function FailureBanner({ run }: { run: Run }) {
  if (run.state !== "FAILED") return null
  const r = describeFailure(run.failure_reason)
  return (
    <section role="alert" data-testid="failure-banner" className="rounded-lg border border-bad/25 border-l-4 border-l-bad bg-bad/[0.06] px-4 py-3 dark:bg-bad/[0.09]">
      <div className="flex items-start gap-3">
        <AlertTriangle className="mt-0.5 size-5 shrink-0 text-bad" aria-hidden />
        <div className="min-w-0 space-y-1">
          <p className="text-[14px] font-semibold text-foreground">
            {r.title}
            {run.failure_reason && <code className="ml-2 rounded bg-background/60 px-1.5 py-0.5 font-mono text-[11px] font-normal text-muted-foreground">{run.failure_reason}</code>}
          </p>
          <p className="text-foreground/90">{r.action}</p>
          {run.failure_detail && (
            <details className="group text-[12px]">
              <summary className="cursor-pointer text-muted-foreground outline-none hover:text-foreground focus-visible:underline">Details</summary>
              <p className="mt-1 break-words font-mono text-muted-foreground">{run.failure_detail}</p>
            </details>
          )}
        </div>
      </div>
    </section>
  )
}
