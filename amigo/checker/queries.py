"""SQL builders. Each returns one query over one key range [%(lo)s, %(hi)s).

Every count and hash is computed inside Postgres; Python only ever receives a
handful of numbers and hex strings per chunk.
"""

from amigo.checker.config import Config, Table
from amigo.checker.normalize import ordered_hash, row_json


def _cfg_sql(cfg: Config, sql: str, schema: str | None = None) -> str:
    """Config SQL rendered and with `%` escaped, because these queries take
    psycopg parameters (a config's `LIKE 'a%'` must not become a placeholder)."""
    return cfg.render(sql, schema).replace("%", "%%")


def _sample_filter(cfg: Config, table: Table) -> str:
    """Extra source condition for a sample run that loads only referenced rows ("" otherwise)."""
    return f" AND ({_cfg_sql(cfg, table.source_filter)})" if table.source_filter else ""


def _orphan_condition(table: Table) -> str:
    """The table's quarantine rule. A rule that comes out NULL (a comparison with a NULL column) means
    "load the row", as a WHERE clause in a transform reads it; without the coalesce such a row would
    count as neither loaded nor quarantined, because NOT (NULL) is NULL too."""
    if not table.quarantine:
        return "false"
    return f"coalesce(({table.quarantine.orphan_condition}), false)"


def source_digest_sql(cfg: Config, table: Table, with_rows: bool = True) -> str:
    """Source side: all rows, the loadable rows' hash, and the orphan keys' hash."""
    key = f"s.{table.key}"
    orphan = _cfg_sql(cfg, _orphan_condition(table))
    rows_hash = (
        ordered_hash(_cfg_sql(cfg, row_json(table.columns, "source")), key, f"NOT ({orphan})")
        if with_rows
        else "NULL"
    )
    return f"""
        SELECT count(*)                                AS total,
               count(*) FILTER (WHERE NOT ({orphan}))  AS loadable,
               {rows_hash}                             AS rows_hash,
               count(*) FILTER (WHERE {orphan})        AS orphans,
               {ordered_hash(f"{key}::text", key, orphan)} AS orphan_keys_hash
        FROM {table.source_table} AS s
        WHERE {key} >= %(lo)s AND {key} < %(hi)s{_sample_filter(cfg, table)}
    """


def target_digest_sql(cfg: Config, table: Table, schema: str, with_rows: bool = True) -> str:
    """Target side: rows loaded into the shadow (or live) table and their hash."""
    key = f"t.{table.key}"
    rows_hash = ordered_hash(_cfg_sql(cfg, row_json(table.columns, "target"), schema), key) if with_rows else "NULL"
    return f"""
        SELECT count(*)    AS loaded,
               {rows_hash} AS rows_hash
        FROM {schema}.{table.name} AS t
        WHERE {key} >= %(lo)s AND {key} < %(hi)s
    """


def quarantine_digest_sql(cfg: Config) -> str:
    """Target side: keys the transform quarantined for this run and table."""
    key = "r.source_key::bigint"
    return f"""
        SELECT count(*)                                        AS rejected,
               {ordered_hash("r.source_key", key)}             AS rejected_keys_hash
        FROM {cfg.quarantine_table} AS r
        WHERE r.run_id = %(run_id)s AND r.table_name = %(table)s
          AND {key} >= %(lo)s AND {key} < %(hi)s
    """


def source_rows_sql(cfg: Config, table: Table) -> str:
    """Per-row normalized values for one chunk, used only to explain a mismatch."""
    key = f"s.{table.key}"
    orphan = _cfg_sql(cfg, _orphan_condition(table))
    return f"""
        SELECT {key} AS key, {_cfg_sql(cfg, row_json(table.columns, "source"))} AS row
        FROM {table.source_table} AS s
        WHERE {key} >= %(lo)s AND {key} < %(hi)s AND NOT ({orphan}){_sample_filter(cfg, table)}
        ORDER BY {key}
    """


def target_rows_sql(cfg: Config, table: Table, schema: str) -> str:
    key = f"t.{table.key}"
    return f"""
        SELECT {key} AS key, {_cfg_sql(cfg, row_json(table.columns, "target"), schema)} AS row
        FROM {schema}.{table.name} AS t
        WHERE {key} >= %(lo)s AND {key} < %(hi)s
        ORDER BY {key}
    """


def orphan_keys_sql(cfg: Config, table: Table) -> str:
    key = f"s.{table.key}"
    orphan = _cfg_sql(cfg, _orphan_condition(table))
    return f"""
        SELECT {key} FROM {table.source_table} AS s
        WHERE {key} >= %(lo)s AND {key} < %(hi)s AND ({orphan}){_sample_filter(cfg, table)}
        ORDER BY {key}
    """


def quarantined_keys_sql(cfg: Config) -> str:
    key = "r.source_key::bigint"
    return f"""
        SELECT {key} FROM {cfg.quarantine_table} AS r
        WHERE r.run_id = %(run_id)s AND r.table_name = %(table)s
          AND {key} >= %(lo)s AND {key} < %(hi)s
        ORDER BY {key}
    """


def chunk_starts_sql(table: Table) -> str:
    """Every `chunk_rows`-th key of the source, in order: the chunk boundaries."""
    key = f"s.{table.key}"
    return f"""
        SELECT key FROM (
            SELECT {key} AS key, row_number() OVER (ORDER BY {key}) AS rn
            FROM {table.source_table} AS s
        ) AS numbered
        WHERE (rn - 1) %% %(chunk_rows)s = 0
        ORDER BY key
    """
