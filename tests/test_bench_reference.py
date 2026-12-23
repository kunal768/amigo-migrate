"""MigrationBench datasets and their hidden reference contracts (bench/).

Static checks for all four datasets; the live check runs the demo-planted reference, whose data
docker-compose.yml always seeds. Pagila, Chinook and pagila-mongo are downloaded, so their live check
is `make bench-reference` after their load.sh, not part of `make test`.
"""

import re
import sys

import pytest

from amigo import settings
from amigo.checker.config import load_config

REPO = settings.REPO_ROOT
BENCH = REPO / "bench"
DATASETS = ["demo-planted", "pagila", "chinook", "pagila-mongo"]
DOWNLOADED = ["pagila", "chinook"]


@pytest.mark.parametrize("dataset", DATASETS)
def test_reference_contract_is_complete(dataset):
    ref = BENCH / "reference" / dataset
    data = BENCH / "datasets" / dataset
    cfg = load_config(ref / "config.toml")
    assert (data / "task.md").read_text().strip()
    assert sorted(p.name for p in ref.iterdir()) == ["config.toml", "transforms"], "only the hidden answer key"
    for name in ("schema_file", "indexes_file", "constraints_file"):
        assert getattr(cfg.target_ddl, name).resolve().is_relative_to(data / "ddl"), "the target DDL is the dataset's"
    shadow = cfg.target_schema
    for table in cfg.tables:
        sql = (ref / "transforms" / f"{table.name}.sql").read_text()
        assert f"{shadow}.{table.name}" in sql
        assert ":lo" in sql and ":hi" in sql
        assert "ON CONFLICT" not in sql.upper()
    assert cfg.live_schema and shadow == f"{cfg.live_schema}_next"


@pytest.mark.parametrize("dataset", DATASETS)
def test_dataset_folder_has_what_the_bench_needs(dataset):
    folder = BENCH / "datasets" / dataset
    assert (folder / "load.sh").stat().st_mode & 0o111
    assert (folder / "README.md").read_text().strip()


@pytest.mark.parametrize("dataset", DOWNLOADED)
def test_downloads_are_pinned(dataset):
    folder = BENCH / "datasets" / dataset
    fetch = (folder / "fetch.sh").read_text()
    assert re.search(r"COMMIT=[0-9a-f]{40}\b", fetch), "pinned to a commit, not a branch"
    assert re.findall(r"\b[0-9a-f]{64}\b", fetch), "every file has a SHA-256"
    assert (folder / "LICENSE").read_text().strip()
    assert (folder / "bad_rows.sql").read_text().strip()


def test_demo_planted_reference_matches_the_demo():
    """The demo reference is a copy of the demo's config, task, DDL and correct transforms."""
    ref = BENCH / "reference" / "demo-planted"
    data = BENCH / "datasets" / "demo-planted"
    paths = {"schema": "target_schema", "indexes": "target_indexes", "constraints": "target_constraints"}
    config = (REPO / "configs" / "demo.toml").read_text()
    for short, seed in paths.items():
        config = config.replace(f'"../seed/{seed}.sql"', f'"../../datasets/demo-planted/ddl/{short}.sql"')
        assert (data / "ddl" / f"{short}.sql").read_text() == (REPO / "seed" / f"{seed}.sql").read_text()
    assert (ref / "config.toml").read_text() == config
    assert (data / "task.md").read_text() == (REPO / "tasks" / "demo.md").read_text()
    for table in ("customers", "orders"):
        correct = REPO / "tests" / "planted_bugs" / f"correct.{table}.sql"
        assert (ref / "transforms" / f"{table}.sql").read_text() == correct.read_text()


def test_demo_planted_reference_transforms_pass_every_check():
    sys.path.insert(0, str(BENCH))
    try:
        import check_reference
    finally:
        sys.path.remove(str(BENCH))
    result = check_reference.check("demo-planted")
    assert result["passed"], result["failed"]
    assert result["checks_passed"] == result["checks_total"] > 0
