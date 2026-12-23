import { useState } from "react"
import { useNavigate } from "react-router"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { Loader2, Sparkles } from "lucide-react"
import { api, ApiError } from "@/lib/api"
import { useMe } from "@/components/AppShell"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/form"
import { Gate } from "@/components/Gate"

interface Endpoints { endpoints: { name: string; locality: string; model: string }[]; default_endpoint: string }
interface Drafted { name: string; tables: string[]; invariants: number; open_questions: string[]; usage: { cost_usd: number } }

/** Write a goal; a model drafts the contract (checker config and task) for review. */
export function DraftForm({ defaultName }: { defaultName: string }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const { data: me } = useMe()
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: () => api.get<Endpoints>("/catalog") })
  const [goal, setGoal] = useState("")
  const [name, setName] = useState<string | null>(null)
  const [endpoint, setEndpoint] = useState<string | null>(null)
  const [targetSchema, setTargetSchema] = useState("app")
  const [replace, setReplace] = useState(false)
  const [exists, setExists] = useState(false)
  const draftName = name ?? defaultName
  const ep = endpoint ?? catalog.data?.default_endpoint
  const m = useMutation({
    mutationFn: () => api.post<Drafted>("/drafts", { name: draftName, goal, endpoint: ep, target_schema: targetSchema, force: replace }),
    onSuccess: (r) => {
      toast.success(`Drafted ${r.name}: ${r.tables.length} tables, ${r.invariants} invariants, ${r.open_questions.length} open questions`)
      qc.invalidateQueries({ queryKey: ["drafts"] })
      qc.invalidateQueries({ queryKey: ["onboarding"] })
      nav(`/contracts/${r.name}`)
    },
    onError: (e) => {
      const message = e instanceof ApiError ? e.message : "The draft failed"
      setExists(message.includes("already exist"))
      toast.error(message.includes("already exist") ? `A draft named ${draftName} is waiting for review. Review it, or replace it.` : message)
    },
  })
  const canDraft = me?.roles.includes("operator")
  return (
    <form className="space-y-3" data-tour="draft-form" onSubmit={(e) => { e.preventDefault(); if (goal.trim()) m.mutate() }}>
      <div className="space-y-1.5">
        <Label htmlFor="goal">What should the migration do?</Label>
        <textarea id="goal" value={goal} onChange={(e) => setGoal(e.target.value)} rows={4} maxLength={4000}
          placeholder="Move customers and orders into app. Lowercase emails, amounts in integer cents, orders without a customer go to quarantine."
          className="w-full rounded-lg border border-input bg-transparent px-2.5 py-2 text-[14px] outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/30" />
        <p className="text-[12px] text-muted-foreground">
          The model sees this goal, the source and target schemas, and a profile of the source with no text values. It drafts every table,
          mapping, quarantine rule and invariant with a reason, and asks what it can't tell. Nothing runs until an approver approves it.
        </p>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="space-y-1.5">
          <Label htmlFor="draft-name">Contract name</Label>
          <Input id="draft-name" value={draftName} onChange={(e) => setName(e.target.value.toLowerCase())} className="font-mono" pattern="[a-z][a-z0-9_]*" />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="draft-endpoint">Model endpoint</Label>
          <Select id="draft-endpoint" value={ep} onChange={(e) => setEndpoint(e.target.value)}>
            {catalog.data?.endpoints.map((x) => <option key={x.name} value={x.name}>{x.name} · {x.model} · {x.locality}</option>)}
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="draft-target">Target schema</Label>
          <Input id="draft-target" value={targetSchema} onChange={(e) => setTargetSchema(e.target.value)} className="font-mono" />
        </div>
      </div>
      {exists && (
        <label className="flex items-center gap-2 text-[13px]">
          <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} className="accent-[var(--primary)]" />
          Replace the draft named <span className="font-mono">{draftName}</span> that is waiting for review
        </label>
      )}
      <Gate reason={!canDraft ? "Drafting needs the operator role." : null}>
        <Button type="submit" disabled={!canDraft || !goal.trim() || m.isPending}>
          {m.isPending ? <><Loader2 className="animate-spin" /> Drafting, this can take a minute</> : <><Sparkles /> Draft the contract</>}
        </Button>
      </Gate>
    </form>
  )
}
