"""SQL a person or a model wrote (an invariant, a quarantine condition in the bench comparison) runs as one
statement over the extended protocol: a string with a second statement in it is refused by Postgres, so it
can't end or change the read transaction a check relies on. The target DDL has its own tests
(tests/test_target_ddl.py)."""

from pathlib import Path

import psycopg
import pytest

from amigo.checker.checks import check_invariant
from amigo.checker.config import Invariant, load_config
from amigo.engine.connections import connect_reader

REPO = Path(__file__).resolve().parent.parent


def test_an_invariant_with_a_second_statement_is_refused():
    cfg = load_config(REPO / "configs" / "demo.toml")
    inv = Invariant(name="two", target="SELECT 1; COMMIT", expected=1)
    with connect_reader("staging") as tgt, connect_reader("staging") as src:
        with pytest.raises(psycopg.Error, match="cannot insert multiple commands"):
            check_invariant(src, tgt, cfg, inv, "app")
        tgt.rollback()
        one = Invariant(name="one", target="SELECT 1", expected=1)
        assert check_invariant(src, tgt, cfg, one, "app")[0] is True


def test_the_bench_comparison_runs_one_statement():
    from amigo.bench.runner import source_query

    query = source_query()
    with pytest.raises(psycopg.Error, match="cannot insert multiple commands"):
        query("SELECT 1; SELECT 2")
    assert query("SELECT 41 + 1") == (42,)
