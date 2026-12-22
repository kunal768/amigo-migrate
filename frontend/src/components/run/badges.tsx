import { CheckCircle2, CircleDashed, Clock, Globe, Lock, Loader2, ShieldCheck, Undo2, XCircle, Copy, Check } from "lucide-react"
import { useState } from "react"
import { cn } from "@/lib/utils"
import type { Policy, RunState } from "@/lib/types"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"

const STATE: Record<RunState, { label: string; tone: "ok" | "warn" | "bad" | "info" | "muted"; icon: typeof Clock }> = {
  PENDING: { label: "Pending", tone: "muted", icon: CircleDashed },
  PLANNING: { label: "Planning", tone: "info", icon: Loader2 },
  SAMPLE_RUN: { label: "Sample run", tone: "info", icon: Loader2 },
  SAMPLE_CHECK: { label: "Checking sample", tone: "info", icon: Loader2 },
  LOADING: { label: "Loading", tone: "info", icon: Loader2 },
  FINAL_CHECK: { label: "Final check", tone: "info", icon: Loader2 },
  AWAITING_APPROVAL: { label: "Awaiting approval", tone: "warn", icon: Clock },
  CUTOVER: { label: "Cutting over", tone: "info", icon: Loader2 },
  DONE: { label: "Done", tone: "ok", icon: CheckCircle2 },
  SAMPLE_PASSED: { label: "Dry run passed", tone: "ok", icon: CheckCircle2 },
  FAILED: { label: "Failed", tone: "bad", icon: XCircle },
  REJECTED: { label: "Rejected", tone: "muted", icon: XCircle },
  ROLLED_BACK: { label: "Rolled back", tone: "muted", icon: Undo2 },
}

const TONE = {
  ok: "bg-ok-soft text-ok border-ok/30",
  warn: "bg-warn-soft text-warn border-warn/30",
  bad: "bg-bad-soft text-bad border-bad/30",
  info: "bg-info-soft text-info border-info/30",
  muted: "bg-muted text-muted-foreground border-border",
}

export function StateBadge({ state, className }: { state: RunState; className?: string }) {
  const s = STATE[state] ?? STATE.PENDING
  const Icon = s.icon
  return (
    <span data-testid="state-badge" className={cn("inline-flex h-6 items-center gap-1.5 rounded-md border px-2 text-xs font-medium", TONE[s.tone], className)}>
      <Icon className={cn("size-3.5", Icon === Loader2 && "animate-spin motion-reduce:animate-none")} aria-hidden />
      {s.label}
    </span>
  )
}

const POLICY: Record<Policy, { label: string; help: string }> = {
  masked: { label: "Masked", help: "The model saw shape-preserving fakes for text and timestamps; numbers were real. Sensitive columns were only described." },
  schema_only: { label: "Schema only", help: "The model saw schemas, check names, key ranges and counts, and no values at all." },
  raw: { label: "Raw", help: "The model saw real values, except sensitive columns, which were only described." },
}

export function PolicyBadge({ policy }: { policy: Policy }) {
  const p = POLICY[policy]
  return (
    <Tooltip>
      <TooltipTrigger render={<span tabIndex={0} />} className="inline-flex h-6 items-center gap-1.5 rounded-md border border-border bg-muted px-2 text-xs font-medium text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring" data-testid="policy-badge">
        <ShieldCheck className="size-3.5 text-muted-foreground" aria-hidden />
        <span className="text-muted-foreground">Data:</span> {p.label}
      </TooltipTrigger>
      <TooltipContent>{p.help}</TooltipContent>
    </Tooltip>
  )
}

export function LocalityBadge({ locality, endpoint }: { locality: "internal" | "external"; endpoint: string }) {
  const Icon = locality === "internal" ? Lock : Globe
  return (
    <Tooltip>
      <TooltipTrigger render={<span tabIndex={0} />} className="inline-flex h-6 items-center gap-1.5 rounded-md border border-border px-2 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <Icon className="size-3.5 text-muted-foreground" aria-hidden />
        <span className="font-mono">{endpoint}</span>
        <span className="text-muted-foreground">· {locality}</span>
      </TooltipTrigger>
      <TooltipContent>
        {locality === "internal" ? "Internal endpoint: runs inside your organization's boundary." : "External endpoint: a third-party service. Tables with sensitive columns can't use it."}
      </TooltipContent>
    </Tooltip>
  )
}

export function ConfigHash({ hash }: { hash: string }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(hash)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      /* clipboard blocked: the full hash is in the tooltip */
    }
  }
  return (
    <Tooltip>
      <TooltipTrigger
        render={<button type="button" onClick={copy} />}
        className="inline-flex h-6 items-center gap-1.5 rounded-md border border-border px-2 font-mono text-xs text-muted-foreground hover:text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
        aria-label={`config ${hash.slice(0, 12)}: copy the full hash`}
        data-testid="config-hash"
      >
        config {hash.slice(0, 12)}
        {copied ? <Check className="size-3.5 text-ok" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
      </TooltipTrigger>
      <TooltipContent className="font-mono">sha256 {hash}<br />The checker config, endpoint and task this run uses, fixed when it started.</TooltipContent>
    </Tooltip>
  )
}

export function SensitiveValue({ value }: { value: unknown }) {
  return (
    <Tooltip>
      <TooltipTrigger render={<span tabIndex={0} />} className="inline-flex items-center gap-1 rounded bg-muted px-1 font-mono text-[12px] text-muted-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring" data-testid="sensitive-value">
        <Lock className="size-3" aria-label="Sensitive column" />
        {String(value)}
      </TooltipTrigger>
      <TooltipContent className="max-w-64">Sensitive column: an admin has tagged it, so its values are never sent to a model and are shown as their length and kinds of characters. A role an admin allows can reveal one row at a time, and each reveal is recorded in the audit log.</TooltipContent>
    </Tooltip>
  )
}
