"""How close a drafted contract is to the hidden reference contract (the e2e track's second grade).

Both contracts load into the same target tables (the dataset's DDL), so tables are matched by target
name. Measured:

- tables: reference tables the draft loads;
- keys: matched tables whose key (and target key column) is the reference's;
- rules: reference quarantine rules the draft has on the same table. On a Postgres source a rule only
  counts when both conditions pick the same source rows: each runs once on the source as amigo_reader,
  and only the count and an md5 of the keys, computed in SQL, come back;
- invariants: reference invariants the draft has a counterpart for: a draft invariant on the same
  target tables whose expected value (its source query, run the same way, or `expected`) is the same;
- sensitive tags: recall and precision of the reference's (table, column) tags.

The comparison never reaches a prompt: it runs after the draft, on the bench's side.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from amigo.checker.config import Config

TARGET_TABLE = re.compile(r"\{target\}\.(\w+)")

# Run one SQL statement on the source (read-only) and return its single row. None: not a Postgres source.
SourceQuery = Callable[[str], tuple | None]


def _ratio(found: int, total: int) -> float | None:
    return round(found / total, 4) if total else None


def compare(draft: Config, reference: Config, query: SourceQuery | None) -> dict:
    ref_tables = {t.name: t for t in reference.tables}
    drafted = {t.name: t for t in draft.tables}
    matched = [n for n in ref_tables if n in drafted]

    keys = [n for n in matched if drafted[n].key == ref_tables[n].key
            and drafted[n].target_key_column == ref_tables[n].target_key_column]

    rules_total = [n for n in ref_tables if ref_tables[n].quarantine]
    rules_found, rules_detail = [], {}
    for n in rules_total:
        mine = drafted.get(n).quarantine if n in drafted else None
        if mine is None:
            rules_detail[n] = "missing"
            continue
        same = _same_rows(ref_tables[n], drafted[n], query)
        rules_detail[n] = {True: "same rows", False: "different rows", None: "present (not compared)"}[same]
        if same is not False:
            rules_found.append(n)

    inv_found, inv_detail = [], {}
    draft_values = [(set(TARGET_TABLE.findall(i.target)), _value(i, query)) for i in draft.invariants]
    for inv in reference.invariants:
        tables, value = set(TARGET_TABLE.findall(inv.target)), _value(inv, query)
        hit = value is not None and any(t == tables and v == value for t, v in draft_values)
        inv_detail[inv.name] = "found" if hit else "missing"
        if hit:
            inv_found.append(inv.name)

    ref_tags = {(t.name, c) for t in reference.tables for c in t.sensitive_columns()}
    draft_tags = {(t.name, c) for t in draft.tables for c in t.sensitive_columns()}
    hits = ref_tags & draft_tags
    return {
        "tables": {"found": len(matched), "total": len(ref_tables), "ratio": _ratio(len(matched), len(ref_tables)),
                   "missing": sorted(set(ref_tables) - set(drafted)), "extra": sorted(set(drafted) - set(ref_tables))},
        "keys": {"right": len(keys), "total": len(matched), "ratio": _ratio(len(keys), len(matched)),
                 "wrong": sorted(set(matched) - set(keys))},
        "rules": {"found": len(rules_found), "total": len(rules_total), "ratio": _ratio(len(rules_found), len(rules_total)),
                  "detail": rules_detail},
        "invariants": {"found": len(inv_found), "total": len(reference.invariants),
                       "ratio": _ratio(len(inv_found), len(reference.invariants)), "detail": inv_detail},
        "sensitive_tags": {"found": len(hits), "total": len(ref_tags), "recall": _ratio(len(hits), len(ref_tags)),
                           "drafted": len(draft_tags), "precision": _ratio(len(hits), len(draft_tags)),
                           "missing": sorted(f"{t}.{c}" for t, c in ref_tags - draft_tags)},
    }


def _same_rows(ref, mine, query: SourceQuery | None) -> bool | None:
    """Do the two quarantine conditions pick the same source rows? None when it can't be run."""
    if query is None:
        return None
    try:
        return _picked(ref, query) == _picked(mine, query)
    except Exception:  # noqa: BLE001 - a drafted condition that doesn't run picks nothing we can compare
        return False


def _picked(table, query: SourceQuery) -> tuple | None:
    key = table.key
    return query(f"SELECT count(*), md5(coalesce(string_agg(s.{key}::text, ',' ORDER BY s.{key}), '')) "
                 f"FROM {table.source_table} s WHERE {table.quarantine.orphan_condition}")


def _value(inv, query: SourceQuery | None):
    if inv.expected is not None:
        return _normal(inv.expected)
    if query is None or inv.source is None:
        return None
    try:
        row = query(inv.source)
    except Exception:  # noqa: BLE001 - a drafted source query that doesn't run has no value
        return None
    return _normal(row[0]) if row else None


def _normal(v):
    """1 and 1.0 and Decimal('1.00') compare equal; text stays text."""
    try:
        return round(float(v), 6)
    except (TypeError, ValueError):
        return str(v)
