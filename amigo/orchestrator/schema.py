"""Read a schema from the database catalog (amigo_reader). Structure only:
column names, types, nullability, keys, enum labels. No comments, no rows."""

import psycopg


def read_schema(conn: psycopg.Connection, schema: str) -> dict:
    tables: dict[str, dict] = {}
    for table, column, type_, nullable in conn.execute(
        """
        SELECT c.table_name, c.column_name,
               CASE WHEN c.data_type = 'USER-DEFINED' THEN c.udt_name ELSE c.data_type END,
               c.is_nullable = 'YES'
        FROM information_schema.columns c
        JOIN information_schema.tables t USING (table_schema, table_name)
        WHERE c.table_schema = %s AND t.table_type = 'BASE TABLE'
        ORDER BY c.table_name, c.ordinal_position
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
        SELECT t.typname, e.enumlabel FROM pg_type t JOIN pg_enum e ON e.enumtypid = t.oid
        WHERE t.typnamespace = to_regnamespace(%s) ORDER BY t.typname, e.enumsortorder
        """,
        (schema,),
    ):
        enums.setdefault(name, []).append(label)
    return {"schema": schema, "tables": tables, "enums": enums}
