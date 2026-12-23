"""Milestone 6: a migration into an empty target. The run builds the target from the approved DDL, the
transform agent is shown that structure (built in a rolled-back scratch schema), and the first cutover
moves the shadow schema in with nothing to keep aside."""

import psycopg
import pytest

from amigo import settings
from amigo.checker.config import load_config
from amigo.cutover import CutoverError, cutover, rollback
from amigo.engine import ddl
from amigo.engine.dev import empty_target, reset_target
from amigo.engine.runner import finalize, load
from amigo.orchestrator.runner import load_constraint_names, load_schemas
from tests.test_engine import CONFIG, approver, cli_cutover, target_q, transforms  # noqa: F401 (approver: a fixture)


@pytest.fixture
def cfg():
    cfg = load_config(CONFIG)
    empty_target(cfg)
    yield cfg
    reset_target(cfg)


def files(cfg):
    return {"schema_file": cfg.target_ddl.schema_file, "indexes_file": cfg.target_ddl.indexes_file,
            "constraints_file": cfg.target_ddl.constraints_file}


def test_the_agent_sees_the_same_target_whether_it_is_built_or_live(cfg):
    from_ddl, names_from_ddl = load_schemas(cfg)["target"], load_constraint_names(cfg)
    assert from_ddl["tables"] and names_from_ddl
    assert target_q("SELECT to_regnamespace('amigo_ddl_scratch') IS NULL")  # rolled back on the target
    with psycopg.connect(settings.staging_read_dsn()) as conn:  # and on staging, where it was built
        assert conn.execute("SELECT to_regnamespace('amigo_ddl_scratch') IS NULL").fetchone()[0]
    reset_target(cfg)  # now with a live schema built from the same DDL
    assert load_schemas(cfg)["target"] == from_ddl
    assert load_constraint_names(cfg) == names_from_ddl


def test_a_ddl_that_fails_says_which_file_and_keeps_nothing(cfg, tmp_path):
    bad = files(cfg) | {"indexes_file": tmp_path / "indexes.sql"}
    bad["indexes_file"].write_text("CREATE INDEX ON no_such_table (id);\n")
    with pytest.raises(ddl.DDLError, match=r"^indexes\.sql: .*no_such_table"):
        ddl.in_scratch_schema(bad, lambda conn, schema: None)
    with psycopg.connect(settings.staging_read_dsn()) as conn:
        assert conn.execute("SELECT to_regnamespace('amigo_ddl_scratch') IS NULL").fetchone()[0]


def test_the_first_cutover_into_an_empty_target_and_no_rollback(cfg):
    assert target_q("SELECT to_regnamespace('app') IS NULL")
    summary = load(CONFIG, transforms(), db="target")
    assert summary.status == "loaded"
    assert finalize(summary.run_id).passed
    cutover(summary.run_id, "april")
    assert target_q("SELECT count(*) FROM app.orders") > 0
    assert target_q("SELECT to_regnamespace('app_prev') IS NULL") and target_q("SELECT to_regnamespace('app_next') IS NULL")
    assert "the target had none" in target_q("SELECT obj_description('app'::regnamespace)")
    with pytest.raises(CutoverError, match="app_prev does not exist, so there is nothing to swap back"):
        rollback(summary.run_id)
    assert target_q("SELECT count(*) FROM app.orders") > 0  # nothing moved


def test_the_cli_says_a_first_cutover_kept_nothing_aside(cfg, approver):  # noqa: F811
    summary = load(CONFIG, transforms(), db="target")
    assert finalize(summary.run_id).passed
    done = cli_cutover(summary.run_id, approver)
    assert done.returncode == 0, done.stderr
    assert "app_next is now app; the first app: the target had none, so there is no app_prev" in done.stdout
    assert "the previous app" not in done.stdout
