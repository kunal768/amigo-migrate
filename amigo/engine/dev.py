"""Development helpers for demos and tests. Destructive: never point these at a
target you care about."""

import psycopg

from amigo.checker.config import Config
from amigo.engine import ddl
from amigo.engine.connections import write_dsn


def reset_target(cfg: Config, comment: str = "live schema before the test") -> None:
    """Empty live `app`; no app_prev, app_next, ledger or landing tables."""
    with psycopg.connect(write_dsn("target")) as conn:
        for schema in ("app_next", "app_prev", "amigo_meta", "amigo_landing"):
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        ddl.recreate_shadow_schema(conn, cfg.target_ddl.schema_file, "app")
        ddl.apply_file_in_schema(conn, cfg.target_ddl.indexes_file, "app")
        ddl.apply_file_in_schema(conn, cfg.target_ddl.constraints_file, "app")
        conn.execute(f"COMMENT ON SCHEMA app IS '{comment}'")
        conn.commit()
