"""The MongoDB source: a collection keyed on an integer `_id`.

Documents reach SQL transforms as `amigo_landing.<collection> (_id bigint, doc jsonb)`, one row per
document, and Python transforms as dicts. In both, BSON types become JSON: dates are ISO 8601 strings in
UTC, decimals and object ids are strings, binary is hex. The checker reads the same documents from
MongoDB itself (amigo/checker/documents.py), never the landing table.

The connection string comes from SOURCE_MONGODB_URI. Give Amigo a user with the `read` role only:
like amigo_reader for Postgres, read-only access is the database's job.
"""

from __future__ import annotations

import base64
import datetime as dt
import decimal
import json
import os
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterator
from itertools import pairwise
from typing import Any, ClassVar

import psycopg
from psycopg import sql

from amigo.checker.config import Config, Table
from amigo.engine.plan import Chunk

SAMPLE_DOCUMENTS = 200  # documents read to describe a collection's fields to the agent
BATCH = 1000


def _client_factory(uri: str):
    import pymongo

    return pymongo.MongoClient(uri, tz_aware=True, uuidRepresentation="standard", serverSelectionTimeoutMS=10_000)


class MongoSource:
    kind = "mongodb"
    # Tests replace this with an in-memory client; nothing else does.
    client_factory: ClassVar = staticmethod(_client_factory)

    def __init__(self, client, database: str):
        self.client, self.db = client, client[database]

    @classmethod
    def connect(cls, database: str) -> MongoSource:
        from amigo import settings  # noqa: F401  (loads the project's .env)

        uri = os.environ.get("SOURCE_MONGODB_URI")
        if not uri:
            raise RuntimeError("SOURCE_MONGODB_URI is not set; add it to the project's .env")
        return cls(cls.client_factory(uri), database)

    def close(self) -> None:
        self.client.close()

    @property
    def checker_handle(self) -> MongoSource:
        return self

    # ------------------------------------------------------------------ reading

    def documents(self, collection: str, lo: int, hi: int) -> Iterator[dict[str, Any]]:
        """Documents with lo <= _id < hi, in _id order, a batch at a time."""
        yield from self.db[collection].find({"_id": {"$gte": lo, "$lt": hi}}).sort("_id", 1).batch_size(BATCH)

    def all_ids(self, collection: str) -> Iterator[int]:
        for d in self.db[collection].find({}, {"_id": 1}).sort("_id", 1).batch_size(10_000):
            yield _int_id(d["_id"], collection)

    def plan_chunks(self, table: Table, chunk_rows: int) -> list[Chunk]:
        """Every `chunk_rows`-th _id starts a chunk; the last ends at max(_id) + 1. Streams the ids."""
        bounds, last = [], None
        for i, key in enumerate(self.all_ids(table.source_table)):
            if i % chunk_rows == 0:
                bounds.append(key)
            last = key
        if last is None:
            return []
        bounds.append(last + 1)
        return [Chunk(table.name, i, lo, hi) for i, (lo, hi) in enumerate(pairwise(bounds))]

    def chunk_starts(self, table: Table, chunk_rows: int) -> list[int]:
        return [c.lo for c in self.plan_chunks(table, chunk_rows)]

    def has_rows(self, table: Table, chunk: Chunk) -> bool:
        return self.db[table.source_table].find_one({"_id": {"$gte": chunk.lo, "$lt": chunk.hi}}, {"_id": 1}) is not None

    def iter_rows(self, table: Table, lo: int, hi: int) -> Iterator[dict[str, Any]]:
        for doc in self.documents(table.source_table, lo, hi):
            yield json.loads(to_json(doc))

    # ------------------------------------------------------------------ landing

    def create_landing(self, dst: psycopg.Connection, table: Table) -> str:
        landing = sql.Identifier("amigo_landing", table.source_table)
        dst.execute("CREATE SCHEMA IF NOT EXISTS amigo_landing")
        dst.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(landing))
        dst.execute(sql.SQL("CREATE UNLOGGED TABLE {} (_id bigint NOT NULL, doc jsonb NOT NULL)").format(landing))
        return f"amigo_landing.{table.source_table}"

    def copy_to_landing(self, dst: psycopg.Connection, table: Table, lo: int, hi: int) -> int:
        n = 0
        target = sql.SQL("COPY {} (_id, doc) FROM STDIN").format(sql.Identifier("amigo_landing", table.source_table))
        with dst.cursor() as cur, cur.copy(target) as copy:
            for doc in self.documents(table.source_table, lo, hi):
                copy.write_row([_int_id(doc["_id"], table.source_table), to_json(doc)])
                n += 1
        return n

    # ------------------------------------------------------------------ the agent's view

    def describe(self, cfg: Config) -> dict:
        """The landing tables a SQL transform reads, and for each collection the fields seen in a sample of
        documents with how often each BSON type appears. Names and counts only, never values."""
        tables, documents = {}, {}
        for collection in dict.fromkeys(t.source_table for t in cfg.tables):
            tables[f"amigo_landing.{collection}"] = {
                "columns": [{"name": "_id", "type": "bigint", "nullable": False},
                            {"name": "doc", "type": "jsonb", "nullable": False}],
                "constraints": []}
            fields: dict[str, Counter] = defaultdict(Counter)
            sampled = 0
            for doc in self.db[collection].find().sort("_id", 1).limit(SAMPLE_DOCUMENTS):
                sampled += 1
                for path, kind in _fields(doc):
                    fields[path][kind] += 1
            documents[collection] = {
                "documents_sampled": sampled,
                "fields": {p: dict(sorted(c.items())) for p, c in sorted(fields.items())},
                "note": "counts per type in the sample; a field missing from a document isn't counted",
            }
        return {"schema": f"mongodb:{self.db.name}", "tables": tables, "enums": {}, "documents": documents}


def _int_id(value: Any, collection: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{collection}: _id must be an integer for chunking; found a {type(value).__name__}")
    return value


def _fields(value: Any, prefix: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for k, v in value.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            yield path, _kind(v)
            yield from _fields(v, path)
    elif isinstance(value, list):
        for v in value:
            yield f"{prefix}[]", _kind(v)
            yield from _fields(v, f"{prefix}[]")


def _kind(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "double"
    if isinstance(v, str):
        return "string"
    if isinstance(v, dict):
        return "object"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dt.datetime):
        return "date"
    return type(v).__name__.lower()


def _json_default(v: Any) -> Any:
    if isinstance(v, dt.datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=dt.UTC)
        return v.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, decimal.Decimal | uuid.UUID):
        return str(v)
    if isinstance(v, bytes):
        return base64.b16encode(v).decode().lower()
    name = type(v).__name__
    if name in ("ObjectId", "Decimal128", "Int64", "Regex", "Timestamp"):
        return str(v.to_decimal()) if name == "Decimal128" else str(v)
    raise TypeError(f"can't convert a {name} to JSON")


def to_json(doc: dict) -> str:
    return json.dumps(doc, default=_json_default, ensure_ascii=False)
