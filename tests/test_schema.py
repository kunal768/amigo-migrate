"""The schemas the agent is shown: the target appears as the run's shadow schema
(`app_next`), with every type and foreign-key target qualified, so a transform
written only from the prompt resolves every name.

Regression: the prompt used to show the live schema `app` with the bare type
`order_status`. Transforms write into `app_next`, where neither `order_status`
(not on the search path) nor `app.order_status` (a different type) works."""

import re

import psycopg
import pytest

from amigo import settings
from amigo.engine import ddl
from amigo.engine.connections import connect_reader, connect_writer
from amigo.orchestrator.feedback import render_prefix
from amigo.orchestrator.runner import load_schemas
from amigo.orchestrator.schema import read_schema

REFERENCES = re.compile(r"REFERENCES ([\w.]+)\(")


@pytest.fixture(scope="module")
def staging_shadow(cfg):
    """app_next in staging, built exactly as the engine builds it for a run."""
    with connect_writer("staging") as conn:
        ddl.recreate_shadow_schema(conn, cfg.target_ddl.schema_file, cfg.target_schema)
        conn.commit()


def typecheck_errors(target: dict) -> list[str]:
    """Insert into each table using only the names the prompt shows. `WHERE false`: Postgres
    resolves every type and checks every assignment, but no row is written. Runs in the same
    kind of session the engine runs transforms in (amigo_writer, default search path)."""
    errors = []
    with connect_writer("staging") as conn:
        for table, spec in target["tables"].items():
            cols = spec["columns"]
            stmt = (f"INSERT INTO {target['schema']}.{table} ({', '.join(c['name'] for c in cols)}) "
                    f"SELECT {', '.join(f'CAST(NULL AS {c['type']})' for c in cols)} WHERE false")
            try:
                with conn.transaction():
                    conn.execute(stmt)
            except psycopg.Error as exc:
                errors.append(f"{table}: {exc.diag.message_primary}")
            for ref in REFERENCES.findall(" ".join(spec["constraints"])):
                if conn.execute("SELECT to_regclass(%s)", (ref,)).fetchone()[0] is None:
                    errors.append(f"{table}: foreign key target {ref} does not resolve")
        for enum, labels in target["enums"].items():
            for label in labels:
                try:
                    with conn.transaction():
                        conn.execute(f"SELECT %s::{enum}", (label,))
                except psycopg.Error as exc:
                    errors.append(f"enum {enum}: {exc.diag.message_primary}")
        conn.rollback()
    return errors


def test_target_schema_is_shown_as_the_shadow_schema_with_qualified_names(cfg):
    target = load_schemas(cfg.target_schema)["target"]
    assert target["schema"] == "app_next"
    assert target["tables"]["orders"]["columns"][3] == {"name": "status", "type": "app_next.order_status",
                                                         "nullable": False}
    assert "FOREIGN KEY (customer_id) REFERENCES app_next.customers(id)" in target["tables"]["orders"]["constraints"]
    assert target["enums"] == {"app_next.order_status": ["pending", "paid", "shipped", "cancelled"]}
    shown = str(target)
    assert not re.search(r"(?<![\w.])app\.", shown), "a name from the live schema reached the prompt"


def test_a_transform_written_from_the_prompt_resolves_every_name(cfg, staging_shadow):
    assert typecheck_errors(load_schemas(cfg.target_schema)["target"]) == []


def test_the_old_prompt_would_have_failed_the_same_check(cfg, staging_shadow):
    """What the prompt showed before the fix: bare enum type. The check above must catch it."""
    target = load_schemas(cfg.target_schema)["target"]
    old = {**target, "tables": {t: {**s, "columns": [{**c, "type": c["type"].removeprefix("app_next.")}
                                                     for c in s["columns"]]}
                                for t, s in target["tables"].items()}}
    errors = typecheck_errors(old)
    assert any('type "order_status" does not exist' in e for e in errors), errors


def test_schemas_and_prefix_are_identical_on_every_read(cfg):
    task = (settings.REPO_ROOT / "tasks" / "demo.md").read_text()
    a, b = load_schemas(cfg.target_schema), load_schemas(cfg.target_schema)
    assert render_prefix(task, a["source"], a["target"]) == render_prefix(task, b["source"], b["target"])


def test_reading_a_schema_leaves_the_session_search_path_as_it_was():
    with connect_reader("target") as conn:
        before = conn.execute("SHOW search_path").fetchone()[0]
        read_schema(conn, "app", present_as="app_next")
        assert conn.execute("SHOW search_path").fetchone()[0] == before
