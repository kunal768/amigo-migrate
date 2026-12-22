"""The checker for document sources (MongoDB): the same three per-chunk checks, computed from documents.

The expected rows come from the source documents themselves, through each column's document path; the
model's transform is never involved. Both sides are reduced to canonical text in Python, the target's
from the same normalized SQL the Postgres checker uses:

  text       NULL and "" are the same; numbers and booleans as JSON writes them
  int        whole numbers (an integral double or a digit string counts)
  numeric    rounded half away from zero to the column's scale, like Postgres round()
  timestamp  UTC, to the microsecond (a date, or an ISO 8601 string; a string with no zone is UTC)

Rows are grouped by document (`_id`, or the table's `target_key` on the target side) and compared as
multisets, so a fanned-out table (one row per array element) needs no row order. One chunk of rows is
held at a time, never a whole collection.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import pairwise
from typing import Any

import psycopg
from psycopg import sql

from amigo.checker import queries
from amigo.checker.checks import (
    MAX_SAMPLES,
    ChunkOutcome,
    SourceDigest,
    TargetDigest,
    compare_content_hash,
    compare_quarantine,
    compare_row_count,
)
from amigo.checker.config import Column, Config, Table
from amigo.checker.normalize import normalize
from amigo.checker.report import MAX_KEY, MIN_KEY, KeyRange, Sample

Row = tuple[str | None, ...]
_MISSING = object()


# ------------------------------------------------------------------ canonical values


def canon(value: Any, col: Column) -> str | None:
    """A source value as the text the target's normalized SQL value prints as."""
    if value is None or value is _MISSING:
        return None
    try:
        if col.type == "text":
            if isinstance(value, bool):
                return "true" if value else "false"
            if isinstance(value, dict | list):
                return json.dumps(value, ensure_ascii=False)
            text = value if isinstance(value, str) else str(value)
            return text or None
        if col.type == "int":
            if isinstance(value, bool):
                raise ValueError
            if isinstance(value, float) and value.is_integer():
                return str(int(value))
            return str(int(value)) if isinstance(value, int) or str(value).strip().lstrip("-").isdigit() else f"!{value}"
        if col.type == "numeric":
            d = Decimal(str(value).strip())
            return str(d.quantize(Decimal(1).scaleb(-col.scale), rounding=ROUND_HALF_UP))
        if col.type == "timestamp":
            if isinstance(value, str):
                value = dt.datetime.fromisoformat(value.strip())
            if isinstance(value, dt.datetime):
                if value.tzinfo is None:
                    value = value.replace(tzinfo=dt.UTC)
                return value.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            raise ValueError
    except (ValueError, InvalidOperation, TypeError):
        pass
    return f"!{type(value).__name__}:{value}"  # a value of the wrong type never matches a real one


def _target_canon(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


# ------------------------------------------------------------------ document paths


def resolve(doc: Any, path: str) -> Any:
    cur = doc
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def doc_rows(doc: dict, table: Table) -> list[Row]:
    """The target rows one document should produce, as canonical text."""
    if not table.rows:
        return [tuple(canon(resolve(doc, c.source), c) for c in table.columns)]
    elements = resolve(doc, table.rows)
    if not isinstance(elements, list):
        return []
    prefix = table.rows + "."
    out = []
    for i, el in enumerate(elements):
        row = []
        for c in table.columns:
            if c.source == f"{table.rows}.#":
                v = i
            elif c.source.startswith(prefix):
                v = resolve(el, c.source[len(prefix):])
            else:
                v = resolve(doc, c.source)
            row.append(canon(v, c))
        out.append(tuple(row))
    return out


# ------------------------------------------------------------------ both sides, one range


def source_rows(src, table: Table, rng: KeyRange) -> dict[int, Counter]:
    out: dict[int, Counter] = {}
    for doc in src.documents(table.source_table, rng.lo, rng.hi):
        rows = doc_rows(doc, table)
        if rows:
            out[doc["_id"]] = Counter(rows)
    return out


def target_rows(tgt: psycopg.Connection, table: Table, schema: str, rng: KeyRange) -> dict[int, Counter]:
    values = sql.SQL(", ").join(sql.SQL(normalize(c.target, c.type, c.scale)) for c in table.columns)
    key = sql.Identifier(table.target_key_column)
    query = sql.SQL("SELECT t.{}, json_build_array({})::text FROM {} AS t WHERE t.{} >= %s AND t.{} < %s").format(
        key, values, sql.Identifier(schema, table.name), key, key)
    out: dict[int, Counter] = {}
    for k, row_json in tgt.execute(query, (rng.lo, rng.hi)):
        row = tuple(_target_canon(v) for v in json.loads(row_json, parse_float=Decimal))
        out.setdefault(k, Counter())[row] += 1
    return out


def _digest(rows: dict[int, Counter]) -> tuple[int, str | None]:
    total = sum(sum(c.values()) for c in rows.values())
    if not total:
        return 0, None
    h = hashlib.sha256()
    for key in sorted(rows):
        for row, n in sorted(rows[key].items(), key=lambda kv: json.dumps(kv[0])):
            h.update(json.dumps([key, list(row), n], ensure_ascii=False).encode())
            h.update(b"\n")
    return total, h.hexdigest()


def check_chunk(src, tgt: psycopg.Connection, cfg: Config, table: Table, schema: str, run_id: str,
                rng: KeyRange) -> ChunkOutcome:
    s_total, s_hash = _digest(source_rows(src, table, rng))
    t_total, t_hash = _digest(target_rows(tgt, table, schema, rng))
    params = {"lo": rng.lo, "hi": rng.hi, "run_id": run_id, "table": table.name}
    rejected, rejected_hash = tgt.execute(queries.quarantine_digest_sql(cfg), params).fetchone()
    s = SourceDigest(total=s_total, loadable=s_total, rows_hash=s_hash, orphans=0, orphan_keys_hash=None)
    t = TargetDigest(loaded=t_total, rows_hash=t_hash, rejected=rejected, rejected_keys_hash=rejected_hash)
    return ChunkOutcome(key_range=rng, row_count=compare_row_count(table, rng, s, t),
                        content_hash=compare_content_hash(table, rng, s, t),
                        quarantine=compare_quarantine(table, rng, s, t), source=s, target=t)


def sample_mismatches(src, tgt: psycopg.Connection, cfg: Config, table: Table, schema: str,
                      rng: KeyRange) -> list[Sample]:
    """Up to MAX_SAMPLES documents whose rows differ: one differing row from each side."""
    s_rows, t_rows = source_rows(src, table, rng), target_rows(tgt, table, schema, rng)
    names = [c.name for c in table.columns]
    samples = []
    for key in sorted(s_rows.keys() | t_rows.keys()):
        s, t = s_rows.get(key, Counter()), t_rows.get(key, Counter())
        if s == t:
            continue
        only_s, only_t = list((s - t).elements()), list((t - s).elements())
        samples.append(Sample(key=key, source=dict(zip(names, only_s[0], strict=True)) if only_s else None,
                              target=dict(zip(names, only_t[0], strict=True)) if only_t else None))
        if len(samples) == MAX_SAMPLES:
            break
    return samples


def plan_ranges(src, table: Table) -> list[KeyRange]:
    starts = src.chunk_starts(table, table.chunk_rows)
    if not starts:
        return [KeyRange(lo=MIN_KEY, hi=MAX_KEY)]
    bounds = [MIN_KEY, *starts[1:], MAX_KEY]
    return [KeyRange(lo=lo, hi=hi) for lo, hi in pairwise(bounds)]


def whole_table(src, tgt: psycopg.Connection, cfg: Config, table: Table, schema: str,
                run_id: str) -> tuple[SourceDigest, TargetDigest]:
    """Row counts over the whole collection and the whole target table (no hashes)."""
    total = 0
    for doc in src.documents(table.source_table, MIN_KEY, MAX_KEY):
        total += len(doc_rows(doc, table))
    (loaded,) = tgt.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, table.name))).fetchone()
    params = {"lo": MIN_KEY, "hi": MAX_KEY, "run_id": run_id, "table": table.name}
    rejected, rejected_hash = tgt.execute(queries.quarantine_digest_sql(cfg), params).fetchone()
    return (SourceDigest(total, total, None, 0, None), TargetDigest(loaded, None, rejected, rejected_hash))
