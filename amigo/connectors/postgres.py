"""The Postgres source: what the engine always did, behind the connector interface."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
from psycopg import sql

from amigo.checker.config import Config, Table
from amigo.engine import ddl
from amigo.engine.copy import copy_range
from amigo.engine.plan import Chunk, plan_chunks


class PostgresSource:
    kind = "postgres"

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn  # amigo_reader, autocommit

    @property
    def checker_handle(self) -> psycopg.Connection:
        return self.conn

    def plan_chunks(self, table: Table, chunk_rows: int) -> list[Chunk]:
        return plan_chunks(self.conn, table.name, table.source_table, table.key, chunk_rows)

    def has_rows(self, table: Table, chunk: Chunk) -> bool:
        query = sql.SQL("SELECT EXISTS (SELECT 1 FROM {} AS s WHERE s.{} >= %s AND s.{} < %s{})").format(
            sql.Identifier(*table.source_table.split(".")), sql.Identifier(table.key), sql.Identifier(table.key),
            sql.SQL(f" AND ({table.source_filter})") if table.source_filter else sql.SQL(""))
        return self.conn.execute(query, (chunk.lo, chunk.hi)).fetchone()[0]

    def create_landing(self, dst: psycopg.Connection, table: Table) -> str:
        return ddl.create_landing_table(dst, self.conn, table.source_table)

    def copy_to_landing(self, dst: psycopg.Connection, table: Table, lo: int, hi: int) -> int:
        landing = f"amigo_landing.{table.source_table.split('.')[1]}"
        return copy_range(self.conn, dst, table.source_table, landing, table.key, lo, hi, where=table.source_filter)

    def iter_rows(self, table: Table, lo: int, hi: int) -> Iterator[dict[str, Any]]:
        """One key range, in key order, from a server-side cursor on its own connection (so a COPY on
        another connection can run at the same time), never all at once."""
        from amigo.engine.connections import connect_source

        query = sql.SQL("SELECT s.* FROM {} AS s WHERE s.{} >= %s AND s.{} < %s{} ORDER BY s.{}").format(
            sql.Identifier(*table.source_table.split(".")), sql.Identifier(table.key), sql.Identifier(table.key),
            sql.SQL(f" AND ({table.source_filter})") if table.source_filter else sql.SQL(""),
            sql.Identifier(table.key))
        with connect_source() as reader, reader.transaction(), reader.cursor(name="amigo_rows") as cur:
            cur.itersize = 2000
            cur.execute(query, (lo, hi))
            cols = [d.name for d in cur.description]
            for row in cur:
                yield dict(zip(cols, row))

    def column_names(self, table: Table) -> list[str]:
        described = self.conn.execute(sql.SQL("SELECT * FROM {} AS s WHERE false").format(
            sql.Identifier(*table.source_table.split(".")))).description or []
        return [d.name for d in described]

    def describe(self, cfg: Config) -> dict:
        from amigo.orchestrator.schema import read_schema

        return read_schema(self.conn, cfg.source_schemas[0])
