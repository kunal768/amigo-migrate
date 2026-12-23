"""Development helpers for demos and tests. Destructive: never point these at a
target you care about."""

import psycopg

from amigo.checker.config import Config
from amigo.engine import ddl
from amigo.engine.connections import write_dsn


def reset_target(cfg: Config, comment: str = "live schema before the test") -> None:
    """An empty live schema; no previous or shadow schema, ledger or landing tables."""
    live = cfg.live_schema
    with psycopg.connect(write_dsn("target")) as conn:
        for schema in (cfg.target_schema, cfg.prev_schema, "amigo_meta", "amigo_landing"):
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        ddl.recreate_shadow_schema(conn, cfg.target_ddl.schema_file, live)
        ddl.apply_file_in_schema(conn, cfg.target_ddl.indexes_file, live)
        ddl.apply_file_in_schema(conn, cfg.target_ddl.constraints_file, live)
        conn.execute(f"COMMENT ON SCHEMA {live} IS '{comment}'")
        conn.commit()


def empty_target(cfg: Config) -> None:
    """A target with no live, previous or shadow schema, ledger or landing tables: a first migration."""
    with psycopg.connect(write_dsn("target")) as conn:
        for schema in (cfg.live_schema, cfg.target_schema, cfg.prev_schema, "amigo_meta", "amigo_landing"):
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        conn.commit()
