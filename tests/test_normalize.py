"""Normalization, evaluated by Postgres itself: values that mean the same thing
must come out identical, and values that differ must not."""

import pytest

from amigo import settings
from amigo.checker.normalize import normalize
from amigo.checker.run import connect_readonly


@pytest.fixture(scope="module")
def db():
    with connect_readonly(settings.source_dsn()) as conn:
        yield conn


def norm(db, expr: str, type_: str, scale: int = 2):
    return db.execute(f"SELECT {normalize(expr, type_, scale)}").fetchone()[0]


def test_null_and_empty_string_are_the_same(db):
    assert norm(db, "NULL::text", "text") == norm(db, "''", "text") is None


def test_whitespace_is_not_empty(db):
    assert norm(db, "' '", "text") == " "


def test_numeric_fixed_scale(db):
    assert norm(db, "12.5", "numeric") == norm(db, "1250 / 100.0", "numeric") == norm(db, "trim(' 12.50 ')::numeric", "numeric")
    assert norm(db, "12.5", "numeric") != norm(db, "13", "numeric")


def test_timestamps_compare_as_instants_in_utc(db):
    local = "timestamp '2025-11-02 00:30' AT TIME ZONE 'America/New_York'"
    utc = "timestamptz '2025-11-02 04:30+00'"
    assert norm(db, local, "timestamp") == norm(db, utc, "timestamp") == "2025-11-02T04:30:00.000000Z"


def test_local_time_read_as_utc_is_caught(db):
    """Planted bug 3 in miniature: the same wall-clock time, read in the wrong zone."""
    right = "timestamp '2024-06-01 12:00' AT TIME ZONE 'America/New_York'"
    wrong = "timestamp '2024-06-01 12:00' AT TIME ZONE 'UTC'"
    assert norm(db, right, "timestamp") != norm(db, wrong, "timestamp")
