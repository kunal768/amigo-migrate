"""Checker config: a TOML file that says what "correct" means for a migration.

The config is written by a person. It names the tables, how each compared
column maps from source to target, which source rows must be quarantined,
and the whole-table invariants. The transform under test never sees it.
"""

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, model_validator

ColumnType = Literal["text", "int", "numeric", "timestamp"]


class Column(BaseModel):
    """One compared column: an SQL expression per side, plus how to normalize it.

    Source expressions use the alias `s`, target expressions the alias `t`.
    """

    name: str
    type: ColumnType
    source: str
    target: str
    scale: int = 2  # numeric only: digits after the point before hashing
    # Admin tag: values of this column never reach a model, under any policy.
    sensitive: bool = False


class Quarantine(BaseModel):
    """Which source rows must land in the quarantine table instead of the target."""

    reason: str
    orphan_condition: str  # SQL over source alias `s`; true = must be quarantined


class Reference(BaseModel):
    """A child table that points at this table: `column` in the child's source table holds this table's key."""

    table: str  # the child's target table name, as named in this config
    column: str  # the column in the child's source table


class Table(BaseModel):
    name: str  # target table name; also `table_name` in the quarantine table
    source_table: str  # schema-qualified, e.g. legacy.customers
    key: str = "id"  # bigint primary key, same name on both sides
    expected_ratio: float = 1.0  # target rows (loaded + quarantined) per source row
    chunk_rows: int = 10_000
    # Sample runs: "full" loads every chunk (parent tables other tables look
    # up), "edges" loads only the first, middle and last chunks, and
    # "referenced" loads only the rows that the sampled chunks of the tables in
    # `referenced_by` point at (a parent table too large to load in full).
    sample: Literal["full", "edges", "referenced"] = "edges"
    referenced_by: list[Reference] = []
    columns: list[Column]
    quarantine: Quarantine | None = None
    # Set by the engine for a sample run, never in a config file: an SQL condition over the
    # source alias `s` that keeps only the rows the sample loads. The checker compares those
    # rows against the same rows in the source.
    source_filter: str | None = None

    @model_validator(mode="after")
    def _referenced_needs_references(self) -> "Table":
        if self.sample == "referenced" and not self.referenced_by:
            raise ValueError(f'{self.name}: sample = "referenced" needs referenced_by (the child tables and columns)')
        if self.referenced_by and self.sample != "referenced":
            raise ValueError(f'{self.name}: referenced_by is only used with sample = "referenced"')
        return self

    @model_validator(mode="after")
    def _reads_real_source(self) -> "Table":
        if self.source_table.split(".")[0] == "amigo_landing":
            raise ValueError("the checker must read the real source, never amigo_landing")
        return self

    @model_validator(mode="after")
    def _key_is_not_sensitive(self) -> "Table":
        if any(c.sensitive and c.name == self.key for c in self.columns):
            raise ValueError(f"{self.name}.{self.key} is the key; key columns can't be tagged sensitive")
        return self

    def sensitive_columns(self) -> set[str]:
        return {c.name for c in self.columns if c.sensitive}


class Invariant(BaseModel):
    """A whole-table fact. The target query must equal the source query or `expected`."""

    name: str
    description: str = ""
    target: str
    source: str | None = None
    expected: int | float | str | None = None

    @model_validator(mode="after")
    def _one_side_of_truth(self) -> "Invariant":
        if (self.source is None) == (self.expected is None):
            raise ValueError(f"invariant {self.name}: set exactly one of `source` or `expected`")
        return self


class TargetDDL(BaseModel):
    """DDL files used by the engine to build the shadow schema (paths resolved)."""

    schema_file: Path
    indexes_file: Path
    constraints_file: Path


class Config(BaseModel):
    name: str
    source_timezone: str
    target_schema: str = "app_next"
    quarantine_table: str = "amigo_meta.rejected_rows"
    target_ddl: TargetDDL
    tables: list[Table]
    invariants: list[Invariant] = []

    @model_validator(mode="after")
    def _references_are_sampled_children(self) -> "Config":
        by_name = {t.name: t for t in self.tables}
        for t in self.tables:
            for ref in t.referenced_by:
                child = by_name.get(ref.table)
                if child is None or child is t:
                    raise ValueError(f"{t.name}: referenced_by names {ref.table!r}, which isn't another table here")
                if child.sample != "edges":
                    raise ValueError(f'{t.name}: referenced_by {ref.table!r} must use sample = "edges"')
        return self

    def render(self, sql: str, target_schema: str | None = None) -> str:
        """Fill the `{target}` and `{source_tz}` placeholders in config SQL."""
        return sql.replace("{target}", target_schema or self.target_schema).replace(
            "{source_tz}", self.source_timezone
        )


def load_config(path: str | Path) -> Config:
    path = Path(path).resolve()
    data = tomllib.loads(path.read_text())
    ddl = data.get("target_ddl", {})
    for key, value in ddl.items():
        ddl[key] = (path.parent / value).resolve()
    if any("source_filter" in t for t in data.get("tables", [])):
        raise ValueError("source_filter is set by the engine for sample runs; it can't be written in a config file")
    return Config.model_validate(data)
