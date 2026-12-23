"""The checks. Each one compares a source digest with a target digest.

Per chunk (one key range), three questions:
  row_count     Did every source row end up somewhere?   source = loaded + quarantined
  content_hash  Do the loaded rows say the same thing?    hash(source rows) = hash(target rows)
  quarantine    Were exactly the right rows quarantined?  orphan keys = quarantined keys

Whole table: the same counts and quarantine sets over the full key space, and
the config's invariants.
"""

import json
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise
from typing import Any

import psycopg

from amigo.checker import queries
from amigo.checker.config import Config, Invariant, Table
from amigo.checker.report import MAX_KEY, MIN_KEY, Failure, KeyRange, Sample

MAX_SAMPLES = 5
MAX_KEYS_LISTED = 20


@dataclass
class SourceDigest:
    total: int
    loadable: int
    rows_hash: str | None
    orphans: int
    orphan_keys_hash: str | None


@dataclass
class TargetDigest:
    loaded: int
    rows_hash: str | None
    rejected: int
    rejected_keys_hash: str | None


@dataclass
class ChunkOutcome:
    """The three per-chunk verdicts (None means the check passed), plus the
    digests they were computed from, which the engine records in its ledger."""

    key_range: KeyRange
    row_count: Failure | None
    content_hash: Failure | None
    quarantine: Failure | None
    source: SourceDigest
    target: TargetDigest

    @property
    def passed(self) -> bool:
        return not (self.row_count or self.content_hash or self.quarantine)


# --------------------------------------------------------------------- digests


def source_digest(src: psycopg.Connection, cfg: Config, table: Table, rng: KeyRange, with_rows: bool = True) -> SourceDigest:
    row = src.execute(queries.source_digest_sql(cfg, table, with_rows), {"lo": rng.lo, "hi": rng.hi}).fetchone()
    return SourceDigest(*row)


def target_digest(
    tgt: psycopg.Connection, cfg: Config, table: Table, schema: str, run_id: str, rng: KeyRange, with_rows: bool = True
) -> TargetDigest:
    params = {"lo": rng.lo, "hi": rng.hi, "run_id": run_id, "table": table.name}
    loaded, rows_hash = tgt.execute(queries.target_digest_sql(cfg, table, schema, with_rows), params).fetchone()
    rejected, rejected_keys_hash = tgt.execute(queries.quarantine_digest_sql(cfg), params).fetchone()
    return TargetDigest(loaded, rows_hash, rejected, rejected_keys_hash)


# ---------------------------------------------------------------- comparisons


def compare_row_count(table: Table, rng: KeyRange | None, src: SourceDigest, tgt: TargetDigest) -> Failure | None:
    """Every source row must be loaded or quarantined, times the expected ratio."""
    expected = round(src.total * table.expected_ratio)
    actual = tgt.loaded + tgt.rejected
    if actual == expected:
        return None
    return Failure(
        key_range=rng,
        message=f"{table.name}: expected {expected} rows (loaded + quarantined), "
        f"found {actual} ({tgt.loaded} loaded + {tgt.rejected} quarantined)",
        source_value=expected,
        target_value=actual,
    )


def compare_content_hash(table: Table, rng: KeyRange, src: SourceDigest, tgt: TargetDigest) -> Failure | None:
    """The loaded rows, normalized and in key order, must hash the same on both sides."""
    if src.rows_hash == tgt.rows_hash:
        return None
    return Failure(
        key_range=rng,
        message=f"{table.name}: row contents differ in key range {rng.label()}",
        source_value=src.rows_hash,
        target_value=tgt.rows_hash,
    )


def compare_quarantine(table: Table, rng: KeyRange | None, src: SourceDigest, tgt: TargetDigest) -> Failure | None:
    """The quarantined keys must be exactly the orphan keys the checker found itself."""
    if src.orphans == tgt.rejected and src.orphan_keys_hash == tgt.rejected_keys_hash:
        return None
    where = rng.label() if rng else "the whole table"
    return Failure(
        key_range=rng,
        message=f"{table.name}: {src.orphans} orphan rows in {where}, "
        f"but {tgt.rejected} quarantined, or not the same keys",
        source_value=src.orphans,
        target_value=tgt.rejected,
    )


# ---------------------------------------------------------------- per chunk


def check_chunk(
    src: psycopg.Connection, tgt: psycopg.Connection, cfg: Config, table: Table, schema: str, run_id: str, rng: KeyRange
) -> ChunkOutcome:
    """Run the three per-chunk checks on one key range. A document source (MongoDB) is read and
    normalized by amigo/checker/documents.py; `src` is then its connector."""
    if cfg.source.kind == "mongodb":
        from amigo.checker import documents

        return documents.check_chunk(src, tgt, cfg, table, schema, run_id, rng)
    s = source_digest(src, cfg, table, rng)
    t = target_digest(tgt, cfg, table, schema, run_id, rng)
    return ChunkOutcome(
        key_range=rng,
        row_count=compare_row_count(table, rng, s, t),
        content_hash=compare_content_hash(table, rng, s, t),
        quarantine=compare_quarantine(table, rng, s, t),
        source=s,
        target=t,
    )


def plan_ranges(src: psycopg.Connection, table: Table, cfg: Config | None = None) -> list[KeyRange]:
    """Split the source key space into ranges of about `chunk_rows` rows.

    The first range starts at MIN_KEY and the last ends at MAX_KEY, so any key
    on the target side, even one that never existed in the source, is covered.
    """
    if cfg is not None and cfg.source.kind == "mongodb":
        from amigo.checker import documents

        return documents.plan_ranges(src, table)
    starts = [r[0] for r in src.execute(queries.chunk_starts_sql(table), {"chunk_rows": table.chunk_rows})]
    if not starts:
        return [KeyRange(lo=MIN_KEY, hi=MAX_KEY)]
    bounds = [MIN_KEY, *starts[1:], MAX_KEY]
    return [KeyRange(lo=lo, hi=hi) for lo, hi in pairwise(bounds)]


# ------------------------------------------------------------ explaining failures


def sample_mismatches(
    src: psycopg.Connection, tgt: psycopg.Connection, cfg: Config, table: Table, schema: str, rng: KeyRange
) -> list[Sample]:
    """Up to MAX_SAMPLES rows that differ inside one failing chunk.

    Reads one chunk (about `chunk_rows` rows) per side, never a whole table.
    """
    if cfg.source.kind == "mongodb":
        from amigo.checker import documents

        return documents.sample_mismatches(src, tgt, cfg, table, schema, rng)
    params = {"lo": rng.lo, "hi": rng.hi}
    source_rows = dict(src.execute(queries.source_rows_sql(cfg, table), params).fetchall())
    target_rows = dict(tgt.execute(queries.target_rows_sql(cfg, table, schema), params).fetchall())
    names = [c.name for c in table.columns]
    samples = []
    for key in sorted(source_rows.keys() | target_rows.keys()):
        s, t = source_rows.get(key), target_rows.get(key)
        if s != t:
            samples.append(Sample(key=key, source=_as_dict(names, s), target=_as_dict(names, t)))
        if len(samples) == MAX_SAMPLES:
            break
    return samples


def quarantine_key_diff(
    src: psycopg.Connection, tgt: psycopg.Connection, cfg: Config, table: Table, run_id: str, rng: KeyRange
) -> tuple[list[int], list[int]]:
    """(orphans not quarantined, quarantined keys that are not orphans) in one chunk."""
    if cfg.source.kind == "mongodb":  # no quarantine rules for documents yet: anything quarantined is wrong
        params = {"lo": rng.lo, "hi": rng.hi, "run_id": run_id, "table": table.name}
        return [], sorted(r[0] for r in tgt.execute(queries.quarantined_keys_sql(cfg), params))[:MAX_KEYS_LISTED]
    params = {"lo": rng.lo, "hi": rng.hi, "run_id": run_id, "table": table.name}
    orphans = {r[0] for r in src.execute(queries.orphan_keys_sql(cfg, table), params)}
    quarantined = {r[0] for r in tgt.execute(queries.quarantined_keys_sql(cfg), params)}
    return sorted(orphans - quarantined)[:MAX_KEYS_LISTED], sorted(quarantined - orphans)[:MAX_KEYS_LISTED]


def _as_dict(names: list[str], row_json: str | None) -> dict[str, Any] | None:
    return None if row_json is None else dict(zip(names, json.loads(row_json)))


# ---------------------------------------------------------------- invariants


def check_invariant(src: psycopg.Connection, tgt: psycopg.Connection, cfg: Config, inv: Invariant, schema: str) -> tuple[bool, Any, Any]:
    """(passed, expected, actual). Expected comes from the source query or a fixed value."""
    actual = _scalar(tgt, cfg.render(inv.target, schema))
    expected = _scalar(src, cfg.render(inv.source)) if inv.source is not None else inv.expected
    return _same(expected, actual), _jsonable(expected), _jsonable(actual)


def _scalar(conn: psycopg.Connection, sql: str) -> Any:
    """One invariant query, sent over the extended protocol (prepare=True), so Postgres refuses a string
    with a second statement in it: an invariant can't end or change the check's read transaction."""
    row = conn.execute(sql, prepare=True).fetchone()
    return row[0] if row else None


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return str(a) == str(b)
    return a == b  # Decimal(1250) == 1250 is True


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else str(v)
    return v
