"""The checker holds transforms only to rules the task states, and treats NULL
and '' the same everywhere (including inside the full_name mapping)."""

from tests.conftest import assert_executed, load_and_check, transform_files

EMPTY_LAST_NAME = """
INSERT INTO app_next.customers (id, first_name, last_name, email, phone, created_at)
SELECT c.id,
       split_part(c.full_name, ' ', 1),
       substr(c.full_name, length(split_part(c.full_name, ' ', 1)) + 2),   -- '' (not NULL) for one-word names
       c.email, c.phone,
       c.created_at AT TIME ZONE 'America/New_York'
FROM amigo_landing.customers AS c
WHERE c.id >= :lo AND c.id < :hi;
"""

# What qwen2.5-coder:7b wrote in the M3 harness gate: '' for one-word names (fine)
# and only the second word as last_name (drops the third word: not fine).
DROPS_THIRD_WORD = """
INSERT INTO app_next.customers (id, first_name, last_name, email, phone, created_at)
SELECT id,
       trim(split_part(full_name, ' ', 1)) AS first_name,
       trim(split_part(full_name, ' ', 2)) AS last_name,
       email,
       phone,
       created_at AT TIME ZONE 'America/New_York' AT TIME ZONE 'UTC' AS created_at
FROM amigo_landing.customers
WHERE id >= :lo AND id < :hi;
"""


def run_customers(cfg, tmp_path, sql: str):
    path = tmp_path / "customers.sql"
    path.write_text(sql)
    return assert_executed(load_and_check(cfg, {**transform_files(), "customers": path}))


def test_empty_string_for_a_missing_last_name_passes(cfg, staging_with_landing, tmp_path):
    report = run_customers(cfg, tmp_path, EMPTY_LAST_NAME)
    assert report.passed, [(c.name, [f.message for f in c.failures[:2]]) for c in report.failed()]


def test_dropping_the_third_word_still_fails_and_only_for_long_names(cfg, staging_with_landing, tmp_path):
    report = run_customers(cfg, tmp_path, DROPS_THIRD_WORD)
    assert "customers.content_hash" in {c.name for c in report.failed()}
    content = next(c for c in report.checks if c.name == "customers.content_hash")
    samples = [s for f in content.failures for s in f.samples]
    assert samples
    for s in samples:  # one- and two-word names are no longer blamed
        assert len(s.source["full_name"].split(" ")) >= 3, s
        assert s.target["full_name"] != s.source["full_name"]
