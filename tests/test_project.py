"""Projects (issue #2): `amigo init` makes a folder whose files are valid as written, and
settings find the project folder. A sample run of the template migration passes."""

import os

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from amigo import settings
from amigo.checker.config import load_config
from amigo.cli import main
from amigo.engine.runner import load
from amigo.models.endpoints import load_endpoints
from amigo.project import InitError, init_project, is_example

TRANSFORM = ("INSERT INTO app_next.accounts (id, email, created_at) "
             "SELECT id, email, created_at AT TIME ZONE 'UTC' FROM amigo_landing.accounts "
             "WHERE id >= :lo AND id < :hi")


def test_init_writes_a_project_whose_files_load(tmp_path, capsys):
    assert main(["init", str(tmp_path / "shop"), "--name", "shop"]) == 0
    folder = tmp_path / "shop"
    assert {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()} == {
        "amigo.toml", ".env.example", ".gitignore", "configs/migration.toml", "configs/models.toml",
        "tasks/migration.md", "ddl/schema.sql", "ddl/indexes.sql", "ddl/constraints.sql"}
    cfg = load_config(folder / "configs" / "migration.toml")
    assert cfg.name == "shop" and cfg.live_schema == "app" and cfg.target_ddl.schema_file.is_file()
    assert "{target}" in cfg.invariants[0].target  # placeholders survive the name substitution
    assert load_endpoints(folder / "configs" / "models.toml").default_endpoint == "local-ollama"
    assert 'name = "shop"' in (folder / "amigo.toml").read_text()
    assert ".env" in (folder / ".gitignore").read_text().split()
    out = capsys.readouterr().out
    assert "amigo run --dry-run" in out
    assert "setup code" in out  # there is no sign-up, so init says how the first admin is made


def test_init_never_overwrites(tmp_path):
    init_project(tmp_path / "p")
    (tmp_path / "p" / "configs" / "migration.toml").write_text("# mine\n")
    with pytest.raises(InitError, match="already has amigo.toml"):
        init_project(tmp_path / "p")
    assert (tmp_path / "p" / "configs" / "migration.toml").read_text() == "# mine\n"
    assert main(["init", str(tmp_path / "p")]) == 1
    with pytest.raises(InitError, match="invalid project name"):
        init_project(tmp_path / "q", name="../evil")


def test_the_project_folder_is_found_from_a_subfolder_or_the_environment(tmp_path, monkeypatch):
    init_project(tmp_path / "p")
    (tmp_path / "p" / "tasks" / "deep").mkdir()
    monkeypatch.delenv("AMIGO_PROJECT", raising=False)
    assert settings.find_project(tmp_path / "p" / "tasks" / "deep") == (tmp_path / "p").resolve()
    assert settings.find_project(tmp_path) == tmp_path.resolve()  # no amigo.toml above: the folder itself
    monkeypatch.setenv("AMIGO_PROJECT", str(tmp_path / "p"))
    assert settings.find_project(tmp_path) == (tmp_path / "p").resolve()


def test_this_repository_is_the_demo_project():
    assert settings.PROJECT_ROOT == settings.REPO_ROOT
    assert settings.default_config() == settings.REPO_ROOT / "configs" / "demo.toml"
    assert settings.default_task() == settings.REPO_ROOT / "tasks" / "demo.md"


@pytest.fixture
def accounts():
    """legacy.accounts in the source, created as the admin role, readable by amigo_reader."""
    admin = make_conninfo(settings.source_dsn(), user="postgres", password=os.environ["POSTGRES_PASSWORD"])
    with psycopg.connect(admin) as conn:
        conn.execute("DROP TABLE IF EXISTS legacy.accounts")
        conn.execute("CREATE TABLE legacy.accounts (id bigint PRIMARY KEY, email text, created_at timestamp NOT NULL)")
        conn.execute("INSERT INTO legacy.accounts SELECT g, CASE WHEN g % 7 = 0 THEN NULL ELSE 'a' || g || '@x.test' END, "
                     "timestamp '2024-01-01' + g * interval '1 hour' FROM generate_series(1, 250) g")
        conn.execute("GRANT SELECT ON legacy.accounts TO amigo_reader")
        conn.commit()
    yield
    with psycopg.connect(admin) as conn:
        conn.execute("DROP TABLE legacy.accounts")
        conn.commit()


def test_a_sample_run_of_the_template_migration_passes(tmp_path, accounts):
    init_project(tmp_path / "p")
    summary = load(tmp_path / "p" / "configs" / "migration.toml", {"accounts": TRANSFORM}, db="staging", mode="sample")
    assert summary.status == "verified", summary.problems
    with psycopg.connect(settings.staging_read_dsn()) as conn:
        assert conn.execute("SELECT count(*) FROM app_next.accounts").fetchone()[0] == 250


def test_the_example_config_is_known_until_someone_changes_it(tmp_path):
    """Setup's Describe step doesn't count `amigo init`'s example as a described migration."""
    init_project(tmp_path / "acme", "Acme Ltd")
    config = tmp_path / "acme" / "configs" / "migration.toml"
    assert is_example(config)
    config.write_text(config.read_text().replace("legacy.accounts", "legacy.members"))
    assert not is_example(config)
    assert not is_example(tmp_path / "acme" / "configs" / "nope.toml")
