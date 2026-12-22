import { CheckCircle2, CircleDashed, Loader2, PauseCircle, XCircle } from "lucide-react"
import { cn } from "@/lib/utils"
import type { VerifyState } from "@/lib/verify"

const STATE: Record<VerifyState, { label: string; tone: string; icon: typeof CircleDashed }> = {
  QUEUED: { label: "Queued", tone: "bg-muted text-muted-foreground border-border", icon: CircleDashed },
  RUNNING: { label: "Checking", tone: "bg-info-soft text-info border-info/30", icon: Loader2 },
  PASSED: { label: "Passed", tone: "bg-ok-soft text-ok border-ok/30", icon: CheckCircle2 },
  FAILED: { label: "Failed checks", tone: "bg-bad-soft text-bad border-bad/30", icon: XCircle },
  ERROR: { label: "Couldn't run", tone: "bg-warn-soft text-warn border-warn/30", icon: XCircle },
}

export function VerifyBadge({ state, interrupted }: { state: VerifyState; interrupted?: boolean }) {
  const s = interrupted ? { label: "Interrupted", tone: STATE.QUEUED.tone, icon: PauseCircle } : STATE[state]
  const Icon = s.icon
  return (
    <span data-testid="verify-badge" className={cn("inline-flex h-6 items-center gap-1.5 rounded-md border px-2 text-xs font-medium", s.tone)}>
      <Icon className={cn("size-3.5", Icon === Loader2 && "animate-spin motion-reduce:animate-none")} aria-hidden />
      {s.label}
    </span>
  )
}
