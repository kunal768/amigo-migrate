"""Suggested invariants from a profile: row counts that must match, sums of money-like columns, counts per
value of status-like columns, and foreign keys that must hold.

Each suggestion carries a kind, the table and columns, and a one-line reason; money sums and per-value
counts on Postgres also carry a source query, and MongoDB row counts a fixed expected number (its
invariants compare with a value). Queries name columns, never values.
"""

from __future__ import annotations

import re

# Matched against the parts of a name (unit_price -> unit, price; TotalAmount -> total, amount).
MONEY = {"amount", "amt", "price", "total", "cost", "fee", "fees", "balance", "salary", "charge", "revenue",
         "subtotal", "tax", "rate", "cents"}


def _money_name(name: str) -> bool:
    parts = re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1_\2", name).lower())
    return bool(set(parts) & MONEY) and parts[-1] not in ("id", "at", "date", "on", "count")
STATUS = re.compile(r"(status|state|type|kind|category|rating|active|flag|level|tier|stage)", re.IGNORECASE)


def _values(n: int) -> str:
    return "1 value" if n == 1 else f"{n} values"


def _q(name: str) -> str:
    return ".".join('"' + part.replace('"', '""') + '"' if not re.fullmatch(r"[a-z_][a-z0-9_]*", part) else part
                    for part in name.split("."))


def postgres_invariants(tables: list[dict], likely_fks: list[dict]) -> list[dict]:
    out = []
    for t in tables:
        name = _q(t["name"])
        out.append({"name": f"{t['name']}.row_count", "kind": "row_count", "table": t["name"],
                    "rows": t["row_count"],
                    "reason": "every row is loaded or quarantined, so counts must add up"})
        for c in t["columns"]:
            col = _q(c["name"])
            kind = _money(t, c)
            if kind:
                expr = f"btrim({col})::numeric" if kind == "text" else col
                out.append({"name": f"{t['name']}.{c['name']}.sum", "kind": "money_sum", "table": t["name"],
                            "column": c["name"], "source": f"SELECT sum({expr}) FROM {name}",
                            "reason": "a money-like column: its total must survive the move"})
            if (c.get("low_cardinality") and (STATUS.search(c["name"]) or c["type"] == "boolean")
                    and not re.search(r"_?id$", c["name"], re.IGNORECASE)):
                out.append({"name": f"{t['name']}.{c['name']}.counts", "kind": "value_counts", "table": t["name"],
                            "column": c["name"],
                            "source": (f"SELECT string_agg(v || '=' || n, ',' ORDER BY v) FROM (SELECT "
                                       f"coalesce({col}::text, '(null)') AS v, count(*) AS n FROM {name} GROUP BY 1) x"),
                            "reason": f"a status-like column with {_values(c['distinct'])}: counts per value must match"})
        for fk in t["foreign_keys"]:
            out.append(_fk(t["name"], fk["columns"], fk["references"]["table"], fk["references"]["columns"],
                           fk.get("orphan_rows"), "declared in the source catalog"))
    for fk in likely_fks:
        out.append(_fk(fk["table"], [fk["column"]], fk["references"]["table"], [fk["references"]["column"]],
                       fk["orphan_rows"], f"likely: name match, {fk['overlap']:.1%} of distinct values found"))
    return out


NUMBER_TYPES = ("numeric", "money", "integer", "bigint", "smallint", "real", "double precision")


def _money(t: dict, c: dict) -> str | None:
    """'number' for a numeric money column, 'text' for text that always holds a number, else None."""
    if c["type"] == "money" or (c["type"].startswith("numeric") and c.get("scale") == 2):
        return "number"
    if not _money_name(c["name"]) or c["name"] in t["primary_key"] or re.search(r"_?id$", c["name"], re.IGNORECASE):
        return None
    if c["type"].startswith(NUMBER_TYPES):
        return "number"
    rows = t["sample_rows"] or t["row_count"]  # counts are from the sample when the table is sampled
    if c.get("numeric_like") and c["numeric_like"] == rows - c["nulls"]:
        return "text"
    return None


def _fk(table, cols, ref_table, ref_cols, orphans, why) -> dict:
    reason = why
    if orphans:
        reason += f"; {orphans} rows point at no parent: quarantine or fix them"
    return {"name": f"{table}.{'_'.join(cols)}.references", "kind": "foreign_key", "table": table,
            "columns": cols, "references": {"table": ref_table, "columns": ref_cols}, "orphan_rows": orphans,
            "reason": reason}


def mongodb_invariants(collections: list[dict]) -> list[dict]:
    out = []
    for c in collections:
        exact = not c["sampled"]
        out.append({"name": f"{c['name']}.documents", "kind": "row_count", "table": c["name"],
                    "expected": c["row_count"],
                    "reason": "one target row per document (or a quarantine entry)"})
        for path, f in c["fields"].items():
            if path.endswith("[]") and f["types"].get("object") and exact:
                out.append({"name": f"{c['name']}.{path}.elements", "kind": "row_count", "table": c["name"],
                            "path": path, "expected": f["present"],
                            "reason": "an array fanned out into rows: one row per element"})
            leaf = path.rsplit(".", 1)[-1]
            if _money_name(leaf) and (f["types"].get("int") or f["types"].get("double") or f.get("numeric_like")):
                mixed = sorted(k for k in f["types"] if k != "null")
                out.append({"name": f"{c['name']}.{path}.sum", "kind": "money_sum", "table": c["name"], "path": path,
                            "reason": f"a money-like field ({', '.join(mixed)}): its total must survive the move; "
                                      "compute the expected sum when the contract is written"})
            if f.get("low_cardinality") and STATUS.search(leaf):
                out.append({"name": f"{c['name']}.{path}.counts", "kind": "value_counts", "table": c["name"],
                            "path": path,
                            "reason": f"a status-like field with {_values(f['distinct'])}: counts per value must match"})
    return out
