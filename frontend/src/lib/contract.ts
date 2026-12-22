// The Review screen's logic: a draft contract against the approved one, item by item, and the person's
// decisions on each item. Pure functions, so they're unit-tested (contract.test.ts).

export interface ContractColumn {
  name: string; type: string; source: string; target: string; scale?: number; sensitive?: boolean; why?: string
  [k: string]: unknown
}
export interface ContractQuarantine { reason: string; orphan_condition: string; why?: string; [k: string]: unknown }
export interface ContractTable {
  name: string; source_table: string; key?: string; chunk_rows?: number; sample?: string; why?: string
  columns: ContractColumn[]; quarantine?: ContractQuarantine | null; [k: string]: unknown
}
export interface ContractInvariant {
  name: string; description?: string; target: string; source?: string | null; expected?: number | string | null; why?: string
  [k: string]: unknown
}
export interface Contract { name?: string; source_timezone?: string; tables: ContractTable[]; invariants?: ContractInvariant[]; [k: string]: unknown }

export interface DraftReview {
  name: string
  draft: Contract
  task: string
  open_questions: string[]
  answers: Record<string, string>
  approved: Contract | null
  approved_task: string | null
  approval: { approved: boolean; approved_by?: string; approved_at?: string; problem?: string } | null
  request: { requested_by: string; ts: string; goal: string; endpoint: string; usage: Record<string, number> } | null
  protected_tags: string[] // "table.column": removing the tag (or the column) needs an approver
}

export type Status = "new" | "changed" | "same" | "dropped"
export type Decision = "accepted" | "removed"
export type Kind = "table" | "column" | "quarantine" | "invariant"

export interface Item {
  key: string // tables.<t> | tables.<t>.columns.<c> | tables.<t>.quarantine | invariants.<n>
  kind: Kind
  table?: string
  name: string
  value: Record<string, unknown> // the draft's (or, for a dropped item, the approved contract's) fields, without children
  approved: Record<string, unknown> | null
  status: Status
}

/** The fields an item compares on: not its `why` and not its children. */
export function fields(value: Record<string, unknown> | null | undefined): Record<string, unknown> | null {
  if (!value) return null
  const out: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(value)) {
    if (k !== "why" && k !== "columns" && k !== "quarantine" && v !== null && v !== undefined) out[k] = v
  }
  return out
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(sortKeys(a)) === JSON.stringify(sortKeys(b))
}

function sortKeys(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(sortKeys)
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b)).map(([k, x]) => [k, sortKeys(x)]))
  return v
}

/** Every item of a contract, keyed. */
export function flatten(c: Contract | null): Map<string, { kind: Kind; table?: string; name: string; value: Record<string, unknown> }> {
  const out = new Map<string, { kind: Kind; table?: string; name: string; value: Record<string, unknown> }>()
  if (!c) return out
  for (const t of c.tables ?? []) {
    out.set(`tables.${t.name}`, { kind: "table", name: t.name, value: t })
    if (t.quarantine) out.set(`tables.${t.name}.quarantine`, { kind: "quarantine", table: t.name, name: t.quarantine.reason, value: t.quarantine })
    for (const col of t.columns ?? []) out.set(`tables.${t.name}.columns.${col.name}`, { kind: "column", table: t.name, name: col.name, value: col })
  }
  for (const inv of c.invariants ?? []) out.set(`invariants.${inv.name}`, { kind: "invariant", name: inv.name, value: inv })
  return out
}

/** The draft's items with their status against the approved contract, then the approved items the draft dropped. */
export function diff(draft: Contract, approved: Contract | null): Item[] {
  const a = flatten(approved)
  const items: Item[] = []
  for (const [key, it] of flatten(draft)) {
    const before = a.get(key)
    const status: Status = !approved || !before ? "new" : same(fields(before.value), fields(it.value)) ? "same" : "changed"
    items.push({ key, ...it, approved: before ? fields(before.value) : null, status })
  }
  const drafted = new Set(items.map((i) => i.key))
  for (const [key, it] of a) {
    if (!drafted.has(key)) items.push({ key, ...it, approved: fields(it.value), status: "dropped" })
  }
  return items
}

/** Fields that differ between the approved item and this one. */
export function changedFields(item: Pick<Item, "value" | "approved">): string[] {
  const now = fields(item.value) ?? {}
  const before = item.approved ?? {}
  return [...new Set([...Object.keys(now), ...Object.keys(before)])].filter((k) => !same(now[k], before[k])).sort()
}

/** An item is decided when the person accepted or removed it, or it is unchanged from the approved contract.
 *  A dropped item is decided when the person keeps it (accepted) or lets it go (removed). */
export function decided(item: Item, decisions: Record<string, Decision>): boolean {
  return item.status === "same" || decisions[item.key] !== undefined
}

/** Removing a table removes everything in it. */
export function isRemoved(item: Pick<Item, "key" | "table">, decisions: Record<string, Decision>): boolean {
  return decisions[item.key] === "removed" || (item.table !== undefined && decisions[`tables.${item.table}`] === "removed")
}

export function pending(items: Item[], decisions: Record<string, Decision>): Item[] {
  return items.filter((i) => !decided(i, decisions) && !isRemoved(i, decisions))
}

/** The contract the person approves: the edited draft, without removed items, with the dropped items they kept. */
export function finalContract(work: Contract, approved: Contract | null, decisions: Record<string, Decision>): Contract {
  const kept = (key: string, table?: string) => !isRemoved({ key, table }, decisions)
  const tables: ContractTable[] = []
  for (const t of work.tables) {
    if (!kept(`tables.${t.name}`)) continue
    tables.push({
      ...t,
      columns: t.columns.filter((c) => kept(`tables.${t.name}.columns.${c.name}`, t.name)),
      quarantine: t.quarantine && kept(`tables.${t.name}.quarantine`, t.name) ? t.quarantine : null,
    })
  }
  let invariants = (work.invariants ?? []).filter((i) => kept(`invariants.${i.name}`))
  // Approved items the draft dropped come back when the person keeps them.
  const keep = (key: string) => decisions[key] === "accepted"
  for (const t of approved?.tables ?? []) {
    let mine = tables.find((x) => x.name === t.name)
    if (!mine && keep(`tables.${t.name}`)) {
      mine = { ...t, columns: [], quarantine: null }
      tables.push(mine)
    }
    if (!mine) continue
    for (const c of t.columns) {
      if (!work.tables.some((x) => x.name === t.name && x.columns.some((y) => y.name === c.name)) && keep(`tables.${t.name}.columns.${c.name}`)) {
        mine.columns = [...mine.columns, c]
      }
    }
    if (t.quarantine && !mine.quarantine && keep(`tables.${t.name}.quarantine`)) mine.quarantine = t.quarantine
  }
  for (const inv of approved?.invariants ?? []) {
    if (!invariants.some((x) => x.name === inv.name) && keep(`invariants.${inv.name}`)) invariants = [...invariants, inv]
  }
  return { ...work, tables, invariants }
}

/** Sensitive tags the final contract no longer has: only an approver may remove them. */
/** The sensitive tags a contract carries, as "table.column". */
export function tagsOf(c: Contract | null): string[] {
  return (c?.tables ?? []).flatMap((t) => t.columns.filter((col) => col.sensitive).map((col) => `${t.name}.${col.name}`))
}

export function removedTags(final: Contract, protectedTags: string[]): string[] {
  const now = new Set(final.tables.flatMap((t) => t.columns.filter((c) => c.sensitive).map((c) => `${t.name}.${c.name}`)))
  return protectedTags.filter((t) => !now.has(t)).sort()
}

/** Replace one item's fields in the working copy (an edit). */
export function editItem(work: Contract, key: string, value: Record<string, unknown>): Contract {
  const parts = key.split(".")
  if (parts[0] === "invariants") {
    return { ...work, invariants: (work.invariants ?? []).map((i) => (i.name === parts.slice(1).join(".") ? { ...i, ...value } as ContractInvariant : i)) }
  }
  const tableName = parts[1]
  return {
    ...work,
    tables: work.tables.map((t) => {
      if (t.name !== tableName) return t
      if (parts.length === 2) return { ...t, ...value, columns: t.columns, quarantine: t.quarantine } as ContractTable
      if (parts[2] === "quarantine") return { ...t, quarantine: { ...t.quarantine, ...value } as ContractQuarantine }
      const col = parts.slice(3).join(".")
      return { ...t, columns: t.columns.map((c) => (c.name === col ? { ...c, ...value } as ContractColumn : c)) }
    }),
  }
}
