"""Source connectors: everything the engine and the checker need from a source, behind one interface.

A connector reads; it never writes to the source. The engine asks it to

  plan_chunks      split a table's key space into ranges of about N rows (real keys as boundaries)
  has_rows         whether a range has any row (sample planning)
  create_landing   create the landing table a SQL transform reads (amigo_landing.<name>)
  copy_to_landing  stream one key range into it
  iter_rows        stream one key range as dicts (Python transforms)
  describe         the source's structure as text for the agent (names and types, never values)

and the checker reads the real source through it, never through landing tables. Postgres sources keep
the checker's SQL path (`checker_handle` is the psycopg connection); a document source gets the
document checker (amigo/checker/documents.py).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Protocol

import psycopg

from amigo.checker.config import Config, Table
from amigo.engine.plan import Chunk


class SourceConnector(Protocol):
    kind: str

    def plan_chunks(self, table: Table, chunk_rows: int) -> list[Chunk]: ...
    def has_rows(self, table: Table, chunk: Chunk) -> bool: ...
    def create_landing(self, dst: psycopg.Connection, table: Table) -> str: ...
    def copy_to_landing(self, dst: psycopg.Connection, table: Table, lo: int, hi: int) -> int: ...
    def iter_rows(self, table: Table, lo: int, hi: int) -> Iterator[dict[str, Any]]: ...
    def describe(self, cfg: Config) -> str: ...

    @property
    def checker_handle(self) -> Any: ...


@contextmanager
def open_source(cfg: Config) -> Iterator[SourceConnector]:
    """The config's source, open for reading. Postgres uses amigo_reader; MongoDB the read-only URI."""
    if cfg.source.kind == "mongodb":
        from amigo.connectors.mongodb import MongoSource

        src = MongoSource.connect(cfg.source.database)
        try:
            yield src
        finally:
            src.close()
        return
    from amigo.connectors.postgres import PostgresSource
    from amigo.engine.connections import connect_source

    with connect_source() as conn:
        yield PostgresSource(conn)
