import { useEffect, useRef, useState } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { Check, Undo2, UserCheck, X } from "lucide-react"
import { api, ApiError } from "@/lib/api"
import type { EngineRunChunks, Me, Report, Run } from "@/lib/types"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Gate } from "@/components/Gate"
import { num } from "@/lib/format"
import { useQuery } from "@tanstack/react-query"

type Action = "approve" | "reject" | "rollback"

export function ApprovalPanel({ run, me }: { run: Run; me: Me }) {
  const qc = useQueryClient()
  const [dialog, setDialog] = useState<Action | null>(null)
  const canDecide = me.roles.includes("approver")
  const startedIt = me.settings.separation_of_duties && run.started_by === me.username
  const awaiting = run.state === "AWAITING_APPROVAL"
  const done = run.state === "DONE"
  const report = useQuery({ queryKey: ["report", run.id, run.state], queryFn: () => api.get<{ report: Report | null }>(`/runs/${run.id}/report`), enabled: awaiting || done })
  const chunks = useQuery({ queryKey: ["chunks", run.id], queryFn: () => api.get<EngineRunChunks[]>(`/runs/${run.id}/chunks`), enabled: awaiting || done })
  const load = chunks.data?.find((r) => r.mode === "full")
  const rows = load?.chunks.reduce((a, c) => a + (c.loaded_rows ?? 0), 0)
  const quarantined = load?.chunks.reduce((a, c) => a + (c.rejected_rows ?? 0), 0)
  const r = report.data?.report

  const blocked = !canDecide ? "Needs the approver role." : startedIt ? "You started this run." : null
  const bar = useRef<HTMLDivElement>(null)

  // The bar is fixed to the bottom of the viewport; reserve its height under the page
  // (--approval-bar-h) so the last row of every panel can scroll into view above it.
  const visible = awaiting || done
  useEffect(() => {
    const el = bar.current
    const root = document.documentElement
    if (!el || !visible) {
      root.style.removeProperty("--approval-bar-h")
      return
    }
    const ro = new ResizeObserver(() => root.style.setProperty("--approval-bar-h", `${el.offsetHeight}px`))
    ro.observe(el)
    return () => { ro.disconnect(); root.style.removeProperty("--approval-bar-h") }
  }, [visible])

  // Keyboard: A approves, R rejects, while no field has focus.
  useEffect(() => {
    if (!awaiting || blocked) return
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement
      if (dialog || e.metaKey || e.ctrlKey || e.altKey || el.closest("input, textarea, [contenteditable], [role=application]")) return
      if (e.key === "a" || e.key === "A") { e.preventDefault(); setDialog("approve") }
      if (e.key === "r" || e.key === "R") { e.preventDefault(); setDialog("reject") }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [awaiting, blocked, dialog])

  if (!awaiting && !done) return null

  return (
    <div ref={bar} className="fixed inset-x-0 bottom-0 z-20 border-t border-border bg-card/95 shadow-[0_-4px_16px_-8px_rgb(0_0_0/0.25)] backdrop-blur supports-[backdrop-filter]:bg-card/85" data-testid="approval-panel">
      <div className="mx-auto flex max-w-[1600px] flex-row flex-wrap items-center justify-between gap-3 px-4 py-2.5 sm:py-3">
        <dl className="flex flex-wrap gap-x-6 gap-y-1 text-[12px] [&>div:not(:last-child)]:hidden sm:[&>div:not(:last-child)]:block">
          <div><dt className="text-muted-foreground">Tables</dt><dd className="font-mono">{r ? new Set(r.checks.map((c) => c.table).filter(Boolean)).size : "–"}</dd></div>
          <div><dt className="text-muted-foreground">Rows loaded</dt><dd className="font-mono">{num(rows)}</dd></div>
          <div><dt className="text-muted-foreground">Quarantined</dt><dd className="font-mono">{num(quarantined)}</dd></div>
          <div><dt className="text-muted-foreground">Chunks verified</dt><dd className="font-mono">{load ? `${num(load.chunks.filter((c) => c.status === "done").length)} of ${num(load.chunks.length)}` : "–"}</dd></div>
          <div><dt className="text-muted-foreground">Checks passed</dt><dd className="font-mono">{r ? `${r.checks_passed} of ${r.checks_total}` : "–"}</dd></div>
        </dl>
        <div className="flex items-center gap-2">
          {awaiting && startedIt && canDecide ? (
            <p data-testid="sod-message" className="flex items-center gap-2 rounded-md border border-warn/40 bg-warn-soft px-3 py-1.5 text-[13px]">
              <UserCheck className="size-4 text-warn" aria-hidden />
              Another approver is needed: you started this run.
            </p>
          ) : awaiting ? (
            <>
              <Gate reason={blocked}><Button variant="outline" disabled={!!blocked} onClick={() => setDialog("reject")}><X /> Reject <kbd className="ml-1 rounded border border-border px-1 font-mono text-[10px] text-muted-foreground">R</kbd></Button></Gate>
              <Gate reason={blocked}><Button disabled={!!blocked} onClick={() => setDialog("approve")}><Check /> Approve cutover <kbd className="ml-1 rounded border border-primary-foreground/30 px-1 font-mono text-[10px]">A</kbd></Button></Gate>
            </>
          ) : (
            <Gate reason={canDecide ? null : "Needs the approver role."}><Button variant="outline" disabled={!canDecide} onClick={() => setDialog("rollback")}><Undo2 /> Roll back</Button></Gate>
          )}
        </div>
      </div>
      {dialog && <DecisionDialog run={run} action={dialog} onClose={() => setDialog(null)} onDone={() => { qc.invalidateQueries({ queryKey: ["run", run.id] }); qc.invalidateQueries({ queryKey: ["report", run.id] }) }} />}
    </div>
  )
}

function DecisionDialog({ run, action, onClose, onDone }: { run: Run; action: Action; onClose: () => void; onDone: () => void }) {
  const [typed, setTyped] = useState("")
  const [reason, setReason] = useState("")
  const m = useMutation({
    mutationFn: () => api.post<Run>(`/runs/${run.id}/${action}`, action === "reject" ? { reason } : { confirm: typed }),
    onSuccess: () => {
      toast.success(action === "approve" ? "Cut over: app_next is now live" : action === "reject" ? "Run rejected; app_next dropped" : "Rolled back: the previous schema is live again")
      onDone()
      onClose()
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Something went wrong"),
  })
  const title = { approve: "Approve the cutover", reject: "Reject this run", rollback: "Roll back the cutover" }[action]
  const ready = action === "reject" ? reason.trim().length > 0 : typed === run.id
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent data-testid={`${action}-dialog`}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {action === "approve" && "app_next becomes the live app schema in one transaction. The current schema is kept as app_prev for rollback."}
            {action === "reject" && "The verified load is marked rejected and app_next is dropped to free the disk. The live schema doesn't change."}
            {action === "rollback" && "The previous schema becomes live again; this run's data moves back to app_next."}
          </DialogDescription>
        </DialogHeader>
        <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); if (ready) m.mutate() }}>
          {action === "reject" ? (
            <>
              <Label htmlFor="reason">Reason</Label>
              <Input id="reason" autoFocus value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why this run shouldn't go live" />
            </>
          ) : (
            <>
              <Label htmlFor="confirm">Type the run ID to confirm: <span className="font-mono">{run.id}</span></Label>
              <Input id="confirm" autoFocus autoComplete="off" className="font-mono" value={typed} onChange={(e) => setTyped(e.target.value)} />
            </>
          )}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
            <Button type="submit" variant={action === "approve" ? "default" : "outline"} disabled={!ready || m.isPending}>{title}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
