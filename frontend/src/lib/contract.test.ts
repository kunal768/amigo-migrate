import { describe, expect, it } from "vitest"

import { changedFields, diff, editItem, finalContract, pending, removedTags, type Contract } from "./contract"

const approved: Contract = {
  name: "shop",
  tables: [
    {
      name: "customers", source_table: "legacy.customers", key: "id", why: "the people",
      columns: [
        { name: "email", type: "text", source: "lower(s.email)", target: "t.email", sensitive: true },
        { name: "phone", type: "text", source: "s.phone", target: "t.phone" },
      ],
      quarantine: null,
    },
  ],
  invariants: [{ name: "customers_count", target: "SELECT count(*) FROM {target}.customers", source: "SELECT count(*) FROM legacy.customers" }],
}

const draft: Contract = {
  name: "shop",
  tables: [
    {
      name: "customers", source_table: "legacy.customers", key: "id", why: "the people, again",
      columns: [
        { name: "email", type: "text", source: "lower(btrim(s.email))", target: "t.email", sensitive: true, why: "trimmed now" },
        { name: "created_at", type: "timestamp", source: "s.created_at", target: "t.created_at" },
      ],
      quarantine: { reason: "no_email", orphan_condition: "s.email IS NULL" },
    },
  ],
  invariants: [{ name: "customers_count", target: "SELECT count(*) FROM {target}.customers", source: "SELECT count(*) FROM legacy.customers", why: "new reason" }],
}

describe("diff", () => {
  const items = diff(draft, approved)
  const status = Object.fromEntries(items.map((i) => [i.key, i.status]))

  it("marks each item new, changed, the same, or dropped by the draft; a reason alone is no change", () => {
    expect(status).toEqual({
      "tables.customers": "same",
      "tables.customers.quarantine": "new",
      "tables.customers.columns.email": "changed",
      "tables.customers.columns.created_at": "new",
      "invariants.customers_count": "same",
      "tables.customers.columns.phone": "dropped",
    })
  })

  it("names the fields that changed", () => {
    expect(changedFields(items.find((i) => i.key === "tables.customers.columns.email")!)).toEqual(["source"])
  })

  it("against no approved contract, everything is new", () => {
    expect(new Set(diff(draft, null).map((i) => i.status))).toEqual(new Set(["new"]))
  })
})

describe("decisions", () => {
  const items = diff(draft, approved)

  it("only unchanged items start decided", () => {
    expect(pending(items, {}).map((i) => i.key).sort()).toEqual([
      "tables.customers.columns.created_at", "tables.customers.columns.email", "tables.customers.columns.phone",
      "tables.customers.quarantine",
    ])
  })

  it("removing a table decides everything in it", () => {
    expect(pending(items, { "tables.customers": "removed" })).toEqual([])
  })

  it("the final contract drops removed items and brings back dropped items the person kept", () => {
    const final = finalContract(draft, approved, {
      "tables.customers.quarantine": "removed", "tables.customers.columns.phone": "accepted",
      "tables.customers.columns.created_at": "removed", "tables.customers.columns.email": "accepted",
    })
    expect(final.tables[0].columns.map((c) => c.name)).toEqual(["email", "phone"])
    expect(final.tables[0].quarantine).toBeNull()
    expect(final.invariants!.map((i) => i.name)).toEqual(["customers_count"])
  })

  it("an edit replaces the item's fields and keeps the rest", () => {
    const edited = editItem(draft, "tables.customers.columns.email", { source: "lower(s.email)" })
    expect(edited.tables[0].columns[0]).toMatchObject({ source: "lower(s.email)", sensitive: true, why: "trimmed now" })
    expect(draft.tables[0].columns[0].source).toBe("lower(btrim(s.email))") // not mutated
  })
})

describe("removedTags", () => {
  it("lists protected tags the final contract lost, by untagging or by removing the column", () => {
    const untagged = editItem(draft, "tables.customers.columns.email", { sensitive: false })
    expect(removedTags(untagged, ["customers.email"])).toEqual(["customers.email"])
    expect(removedTags(finalContract(draft, approved, { "tables.customers.columns.email": "removed" }), ["customers.email"]))
      .toEqual(["customers.email"])
    expect(removedTags(draft, ["customers.email"])).toEqual([])
  })
})
