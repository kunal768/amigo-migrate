"""Transform placeholder handling (amigo/engine/transform.py)."""

import pytest

from amigo.engine.transform import TransformError, bind, placeholders, validate


def test_rejects_transform_without_chunk_bounds():
    with pytest.raises(TransformError, match=":hi, :lo"):
        validate("INSERT INTO app_next.customers SELECT * FROM amigo_landing.customers")


def test_rejects_transform_with_only_one_bound():
    with pytest.raises(TransformError, match=":hi"):
        validate("INSERT INTO t SELECT * FROM s WHERE id >= :lo")


def test_casts_are_not_placeholders():
    sql = "SELECT x::lo, y::hi FROM s WHERE id >= :lo AND id < :hi"
    assert placeholders(sql) == {"lo", "hi"}
    assert bind(sql) == "SELECT x::lo, y::hi FROM s WHERE id >= %(lo)s AND id < %(hi)s"


def test_bind_escapes_literal_percent_and_binds_run_id():
    sql = "INSERT INTO q SELECT :run_id FROM s WHERE name LIKE 'a%' AND id >= :lo AND id < :hi"
    assert bind(sql) == (
        "INSERT INTO q SELECT %(run_id)s FROM s WHERE name LIKE 'a%%' AND id >= %(lo)s AND id < %(hi)s"
    )
