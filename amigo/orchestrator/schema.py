"""Read a schema from the database catalog (amigo_reader). Structure only:
column names, types, nullability, keys, enum labels. No comments, no rows.

Every name is schema-qualified (types, foreign-key targets), because the
catalog is read with an empty search path. `present_as` then renames the
schema: the target is read from the live `app` schema, but the agent's
transforms write into the run's shadow schema (`app_next`), where `app`'s
types and tables don't resolve. The agent must see the names it can use.
"""

import re

import psycopg


def read_schema(conn: psycopg.Connection, schema: str, present_as: str | None = None) -> dict:
    previous = conn.execute("SELECT current_setting('search_path')").fetchone()[0]
    conn.execute("SELECT set_config('search_path', 'pg_catalog', false)")  # format_type qualifies every name
    try:
        out = _read(conn, schema)
    finally:
        conn.execute("SELECT set_config('search_path', %s, false)", (previous,))
    return _rename(out, schema, present_as) if present_as and present_as != schema else out


def _read(conn: psycopg.Connection, schema: str) -> dict:
    tables: dict[str, dict] = {}
    for table, column, type_, nullable in conn.execute(
        """
        SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull
        FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE c.relnamespace = to_regnamespace(%s) AND c.relkind IN ('r', 'p')
          AND a.attnum > 0 AND NOT a.attisdropped
        ORDER BY c.relname, a.attnum
        """,
        (schema,),
    ):
        tables.setdefault(table, {"columns": [], "constraints": []})["columns"].append(
            {"name": column, "type": type_, "nullable": nullable})
    for table, definition in conn.execute(
        """
        SELECT cl.relname, pg_get_constraintdef(co.oid)
        FROM pg_constraint co JOIN pg_class cl ON cl.oid = co.conrelid
        WHERE co.connamespace = to_regnamespace(%s) AND co.contype IN ('p', 'f', 'u', 'c')
        ORDER BY cl.relname, co.contype, co.conname
        """,
        (schema,),
    ):
        if table in tables:
            tables[table]["constraints"].append(definition)
    enums: dict[str, list[str]] = {}
    for name, label in conn.execute(
        """
        SELECT format_type(t.oid, NULL), e.enumlabel FROM pg_type t JOIN pg_enum e ON e.enumtypid = t.oid
        WHERE t.typnamespace = to_regnamespace(%s) ORDER BY t.typname, e.enumsortorder
        """,
        (schema,),
    ):
        enums.setdefault(name, []).append(label)
    return {"schema": schema, "tables": tables, "enums": enums}


def constraint_names(conn: psycopg.Connection, schema: str) -> frozenset[str]:
    """The names of the schema's constraints (they appear in errors such as 'violates check constraint')."""
    return frozenset(r[0] for r in conn.execute(
        "SELECT conname FROM pg_constraint WHERE connamespace = to_regnamespace(%s)", (schema,)))


def _rename(out: dict, schema: str, new: str) -> dict:
    """`app.order_status` -> `app_next.order_status`, `REFERENCES app.customers` -> `app_next.customers`."""
    pattern = re.compile(rf'(?<![\w."]){re.escape(schema)}\.')

    def sub(text: str) -> str:
        return pattern.sub(f"{new}.", text)

    tables = {
        name: {"columns": [{**c, "type": sub(c["type"])} for c in t["columns"]],
               "constraints": [sub(d) for d in t["constraints"]]}
        for name, t in out["tables"].items()
    }
    return {"schema": new, "tables": tables, "enums": {sub(k): v for k, v in out["enums"].items()}}
