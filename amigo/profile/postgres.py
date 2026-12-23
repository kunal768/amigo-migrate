"""Profile a Postgres source: every table of the given schemas, read as amigo_reader.

All statistics are computed in SQL (one aggregate scan per table, plus one query per likely foreign
key); no table is pulled into Python. Tables above SAMPLE_ABOVE rows are read through a repeatable
Bernoulli sample of about SAMPLE_ROWS rows, and the profile says so.

What a column's entry holds is counts, rates, lengths, and min/max for numbers and dates. No text
value, ever, unless top values are switched on (amigo/profile/__init__.py).
"""

from __future__ import annotations

import re
from typing import Any

import psycopg
from psycopg import sql

SAMPLE_ABOVE = 200_000      # rows; bigger tables are profiled from a sample
SAMPLE_ROWS = 100_000       # about this many rows in the sample
EXACT_COUNT_BELOW = 10_000_000  # rows (planner estimate); bigger tables get the estimate as their row count
LOW_CARDINALITY = 20        # at most this many distinct values: a status-like column
TOP_VALUES = 10
KEY_NAME = re.compile(r"(id|code|key|sku|number|no|uuid)$", re.IGNORECASE)
SEED = 20261222             # REPEATABLE seed, so the same data gives the same profile

NUMERIC = {"smallint", "integer", "bigint", "numeric", "real", "double precision", "money"}
INTEGER = {"smallint", "integer", "bigint"}
TEMPORAL = {"date", "timestamp without time zone", "timestamp with time zone"}
TEXT = {"text", "character varying", "character", "citext", "name"}
# Types whose values compare with = (count DISTINCT works directly); others are compared as text.
COMPARABLE = NUMERIC | TEMPORAL | TEXT | {"boolean", "uuid", "bytea", "interval", "time without time zone",
                                          "time with time zone", "inet", "cidr", "macaddr", "jsonb", "tsvector"}

TABLES = """
    SELECT n.nspname, c.relname, c.oid, greatest(c.reltuples, 0)::bigint AS estimate,
           c.relkind = 'p' AS partitioned
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p') AND NOT c.relispartition
    ORDER BY 1, 2"""
PARTITION_ESTIMATE = """
    SELECT coalesce(sum(greatest(c.reltuples, 0)), 0)::bigint FROM pg_inherits i
    JOIN pg_class c ON c.oid = i.inhrelid WHERE i.inhparent = %s"""
COLUMNS = """
    SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
           CASE WHEN t.typtype = 'd' THEN format_type(t.typbasetype, NULL) ELSE format_type(a.atttypid, NULL) END,
           t.typtype = 'e', t.typcategory = 'A',
           CASE WHEN a.atttypid = 'numeric'::regtype AND a.atttypmod > 0 THEN ((a.atttypmod - 4) & 65535) END
    FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
    WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum"""
CONSTRAINTS = """
    SELECT con.contype, con.conname,
           array(SELECT a.attname FROM unnest(con.conkey) WITH ORDINALITY k(n, i)
                 JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.n ORDER BY k.i),
           fn.nspname || '.' || fc.relname,
           array(SELECT a.attname FROM unnest(con.confkey) WITH ORDINALITY k(n, i)
                 JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.n ORDER BY k.i)
    FROM pg_constraint con
    LEFT JOIN pg_class fc ON fc.oid = con.confrelid LEFT JOIN pg_namespace fn ON fn.oid = fc.relnamespace
    WHERE con.conrelid = %s AND con.contype IN ('p', 'u', 'f') ORDER BY con.contype, con.conname"""
N_DISTINCT = "SELECT attname, n_distinct FROM pg_stats WHERE schemaname = %s AND tablename = %s"


def profile_schemas(conn: psycopg.Connection, schemas: list[str], top_values: bool = False,
                    allowed=lambda table, column: True, tagged=lambda table, column: False) -> list[dict]:
    """One entry per table. `allowed(table, column)`: may that column get top values. `tagged(table,
    column)`: the contract marks it sensitive, so it gets its name and type only: no value stats are
    computed for it at all."""
    tables = []
    for schema, name, oid, estimate, partitioned in conn.execute(TABLES, (schemas,)).fetchall():
        if partitioned:
            estimate = conn.execute(PARTITION_ESTIMATE, (oid,)).fetchone()[0]
        tables.append(_profile_table(conn, schema, name, oid, estimate, top_values, allowed, tagged))
    return tables


def _profile_table(conn, schema: str, name: str, oid: int, estimate: int, top_values: bool, allowed,
                   tagged=lambda table, column: False) -> dict:
    qualified = f"{schema}.{name}"
    ident = sql.Identifier(schema, name)
    columns = [{"name": c, "type": typ, "nullable": nullable, "_base": base, "_enum": enum, "_array": array,
                "_scale": scale}
               for c, typ, nullable, base, enum, array, scale in conn.execute(COLUMNS, (oid,)).fetchall()]
    if estimate < EXACT_COUNT_BELOW:
        row_count = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(ident)).fetchone()[0]
        estimated = False
    else:
        row_count, estimated = estimate, True
    sampled = row_count > SAMPLE_ABOVE
    source = _sample(ident, row_count) if sampled else ident

    secret = {c["name"] for c in columns if tagged(qualified, c["name"])}
    stats = _column_stats(conn, source, [c for c in columns if c["name"] not in secret])
    sample_rows = stats.pop("_rows")
    n_distinct = dict(conn.execute(N_DISTINCT, (schema, name)).fetchall()) if sampled else {}
    for col in columns:
        if col["name"] in secret:
            col["sensitive"] = True  # name, type and nullable only: nothing was computed from its values
            continue
        _finish_column(col, stats[col["name"]], sample_rows, row_count, sampled, n_distinct.get(col["name"]))

    entry: dict[str, Any] = {
        "name": qualified, "row_count": row_count, "row_count_estimated": estimated, "sampled": sampled,
        "sample_rows": sample_rows if sampled else None, "columns": columns,
        "primary_key": [], "unique": [], "foreign_keys": []}
    for kind, conname, cols, ref_table, ref_cols in conn.execute(CONSTRAINTS, (oid,)).fetchall():
        if kind == "p":
            entry["primary_key"] = list(cols)
        elif kind == "u":
            entry["unique"].append(list(cols))
        else:
            entry["foreign_keys"].append({"name": conname, "columns": list(cols),
                                          "references": {"table": ref_table, "columns": list(ref_cols)},
                                          "source": "catalog"})
    entry["key_candidates"] = _key_candidates(conn, ident, entry)
    if top_values:
        for col in columns:
            if col.get("low_cardinality") and allowed(qualified, col["name"]) and col["name"] not in secret:
                col["top_values"] = _top_values(conn, source, col["name"])
    for col in columns:
        for private in [k for k in col if k.startswith("_")]:
            del col[private]
    return entry


def _sample(ident, row_count: int):
    """About SAMPLE_ROWS rows of the table, the same rows every time (REPEATABLE), as a subquery."""
    return sql.SQL("(SELECT * FROM {} TABLESAMPLE BERNOULLI ({}) REPEATABLE ({}))").format(
        ident, sql.Literal(min(100.0, 100.0 * SAMPLE_ROWS / row_count)), sql.Literal(SEED))


def _column_stats(conn, source, columns: list[dict]) -> dict:
    """One scan: per column, non-NULL count, distinct count, and the type's extra figures."""
    parts, names = [sql.SQL("count(*)")], ["_rows"]
    for col in columns:
        c = sql.Identifier(col["name"])
        base = col["_base"]
        distinct = c if (base in COMPARABLE or col["_enum"]) and not col["_array"] else sql.SQL("{}::text").format(c)
        parts += [sql.SQL("count({})").format(c), sql.SQL("count(DISTINCT {})").format(distinct)]
        names += [(col["name"], "non_null"), (col["name"], "distinct")]
        if base in NUMERIC or base in TEMPORAL:
            cast = "numeric" if base in NUMERIC else "text"
            parts += [sql.SQL("min({})::" + cast).format(c), sql.SQL("max({})::" + cast).format(c)]
            names += [(col["name"], "min"), (col["name"], "max")]
        if base in TEXT and not col["_array"]:
            parts += [sql.SQL("min(length({}))").format(c), sql.SQL("max(length({}))").format(c),
                      sql.SQL("count(*) FILTER (WHERE {} = '')").format(c),
                      sql.SQL("count(*) FILTER (WHERE {} <> btrim({}))").format(c, c),
                      sql.SQL("count(*) FILTER (WHERE {} ~ '^\\s*[-+]?([0-9]+\\.?[0-9]*|\\.[0-9]+)\\s*$')").format(c),
                      sql.SQL("count(*) FILTER (WHERE {} <> lower({}))").format(c, c)]
            names += [(col["name"], k) for k in ("min_length", "max_length", "empty", "padded", "numeric_like",
                                                 "not_lowercase")]
    row = conn.execute(sql.SQL("SELECT {} FROM {} AS s").format(sql.SQL(", ").join(parts), source)).fetchone()
    out: dict = {"_rows": row[0]}
    for (col, key), value in zip(names[1:], row[1:]):
        out.setdefault(col, {})[key] = value
    return out


def _finish_column(col: dict, s: dict, sample_rows: int, row_count: int, sampled: bool,
                   n_distinct: float | None) -> None:
    nulls = sample_rows - s["non_null"]
    col["nulls"] = nulls  # in the sample, when the table is sampled
    col["null_rate"] = round(nulls / sample_rows, 4) if sample_rows else 0.0
    distinct = s["distinct"]
    if sampled:
        # pg_stats when the table has been analyzed (negative: a fraction of the rows), else the sample.
        if n_distinct is not None:
            distinct = int(-n_distinct * row_count) if n_distinct < 0 else int(n_distinct)
        col["distinct_estimated"] = True
    col["distinct"] = distinct
    col["low_cardinality"] = 0 < distinct <= LOW_CARDINALITY and distinct < max(row_count, 1)
    base = col["_base"]
    if "min" in s:
        col["min"], col["max"] = (s["min"], s["max"]) if base in TEMPORAL else (_number(s["min"]), _number(s["max"]))
    if base in TEXT and not col["_array"]:
        col["length"] = {"min": s["min_length"], "max": s["max_length"]}
        for key in ("empty", "padded", "numeric_like", "not_lowercase"):
            col[key] = s[key]
    if col["_scale"] is not None:
        col["scale"] = col["_scale"]


def _number(v):
    if v is None:
        return None
    return int(v) if v == int(v) else float(v)


def _key_candidates(conn, ident, entry: dict) -> list[str]:
    """Single integer, uuid or key-named text columns with no NULL and no repeat (a unique last_name is
    not a key). On a sampled table, the first three such columns are checked against the whole table."""
    rows = entry["sample_rows"] or entry["row_count"]
    keyish = [c for c in entry["columns"] if c.get("null_rate") == 0 and (
        c["_base"] in INTEGER or c["_base"] == "uuid" or (c["_base"] in TEXT and KEY_NAME.search(c["name"])))]
    seen = [c for c in keyish if rows and c["distinct"] >= rows and not c.get("distinct_estimated")]
    if entry["sampled"]:
        seen = []
        for c in keyish[:3]:
            n, d = conn.execute(sql.SQL("SELECT count(*), count(DISTINCT {c}) FROM {t} WHERE {c} IS NOT NULL").format(
                c=sql.Identifier(c["name"]), t=ident)).fetchone()
            if n == entry["row_count"] and d == n:
                seen.append(c)
    return [c["name"] for c in seen]


def _top_values(conn, source, column: str) -> list[dict]:
    rows = conn.execute(sql.SQL("SELECT {c}::text, count(*) FROM {t} AS s GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {n}").format(
        c=sql.Identifier(column), t=source, n=sql.Literal(TOP_VALUES))).fetchall()
    return [{"value": v, "count": n} for v, n in rows]


# ------------------------------------------------------------------ likely foreign keys

def _stem(name: str) -> str:
    """'customer_id' -> 'customer', 'CustomerId' -> 'customer'."""
    return re.sub(r"_?id$", "", name, flags=re.IGNORECASE).lower()


def _singular(table: str) -> set[str]:
    bare = table.split(".")[-1].lower()
    forms = {bare}
    for suffix, repl in (("ies", "y"), ("es", ""), ("s", "")):
        if bare.endswith(suffix):
            forms.add(bare[: -len(suffix)] + repl)
    return forms


def likely_foreign_keys(conn: psycopg.Connection, tables: list[dict]) -> list[dict]:
    """Column pairs that look like a foreign key the catalog doesn't declare: the child column's name
    names the parent and its single-column key (`customer_id` -> customer.customer_id or customers.id),
    and most of its distinct values are found there. Also measured for declared foreign keys, whose
    orphans are 0 unless the constraint is NOT VALID. Counts only."""
    keys = {}
    for t in tables:
        key = t["primary_key"] if len(t["primary_key"]) == 1 else t["key_candidates"][:1]
        if key:
            keys[t["name"]] = key[0]
    found = []
    for child in tables:
        declared = {(fk["columns"][0], fk["references"]["table"]) for fk in child["foreign_keys"]
                    if len(fk["columns"]) == 1}
        own_key = keys.get(child["name"])
        for col in child["columns"]:
            name = col["name"]
            if name == own_key or not re.search(r"_?id$", name, re.IGNORECASE) or col.get("null_rate", 1) == 1:
                continue
            for parent, pkey in keys.items():
                if parent == child["name"] or (name, parent) in declared:
                    continue
                # The parent is the table the column names (customer_id -> customer or customers), keyed
                # on the same name or on id.
                if _stem(name) not in _singular(parent) or not (pkey == name or pkey.lower() == "id"):
                    continue
                overlap = _overlap(conn, child, name, parent, pkey)
                if overlap and overlap["overlap"] >= 0.9:
                    found.append({"table": child["name"], "column": name,
                                  "references": {"table": parent, "column": pkey},
                                  "reason": "name match and value overlap", **overlap})
    return found


def orphan_counts(conn: psycopg.Connection, tables: list[dict]) -> None:
    """Add orphan_rows to each declared single-column foreign key (0 unless NOT VALID or disabled)."""
    by_name = {t["name"]: t for t in tables}
    for child in tables:
        for fk in child["foreign_keys"]:
            if len(fk["columns"]) == 1 and fk["references"]["table"] in by_name:
                o = _overlap(conn, child, fk["columns"][0], fk["references"]["table"], fk["references"]["columns"][0])
                fk["orphan_rows"] = o["orphan_rows"] if o else None


def _overlap(conn, child: dict, column: str, parent: str, pkey: str) -> dict | None:
    c_ident = sql.Identifier(*child["name"].split("."))
    source = _sample(c_ident, child["row_count"]) if child["sampled"] else c_ident
    query = sql.SQL("""
        SELECT count(DISTINCT s.{c}), count(DISTINCT s.{c}) FILTER (WHERE p.{k} IS NOT NULL),
               count(*) FILTER (WHERE s.{c} IS NOT NULL AND p.{k} IS NULL)
        FROM {src} AS s LEFT JOIN {parent} AS p ON p.{k} = s.{c}""").format(
        c=sql.Identifier(column), k=sql.Identifier(pkey), src=source, parent=sql.Identifier(*parent.split(".")))
    try:
        distinct, matched, orphans = conn.execute(query).fetchone()
    except psycopg.errors.UndefinedFunction:  # no = between the two types
        return None
    if not distinct:
        return None
    return {"overlap": round(matched / distinct, 4), "orphan_rows": orphans, "sampled": child["sampled"]}
