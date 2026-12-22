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


class Source(BaseModel):
    """Where the source data lives. Postgres (the default) is read with SQL; a MongoDB source is read
    through amigo/connectors/mongodb.py, and its tables' column `source`s are document paths."""

    kind: Literal["postgres", "mongodb"] = "postgres"
    database: str | None = None  # mongodb: the database that holds the collections


class Table(BaseModel):
    name: str  # target table name; also `table_name` in the quarantine table
    source_table: str  # schema-qualified, e.g. legacy.customers; for MongoDB, the collection name
    key: str = "id"  # bigint primary key, same name on both sides (MongoDB: "_id", an integer)
    # MongoDB: an array field whose elements each become one target row (orders -> order items).
    # Column paths that start with this field read the element; "<rows>.#" is its 0-based index.
    rows: str | None = None
    # The target column that holds the source key, when it isn't `key` (a fanned-out table's parent id).
    target_key: str | None = None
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
    # Which languages a transform for this table may be written in. "python" runs in the Docker sandbox
    # (amigo/engine/sandbox.py); the engine refuses a Python transform for a table that doesn't list it.
    transform_languages: list[Literal["sql", "python"]] = ["sql"]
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

    @property
    def target_key_column(self) -> str:
        return self.target_key or self.key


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
    source: Source = Source()
    target_schema: str = "app_next"  # the shadow schema a run loads into
    live_schema: str = "app"  # the schema applications read; cutover swaps the shadow in as this name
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

    @model_validator(mode="after")
    def _schema_names(self) -> "Config":
        import re

        names = [self.target_schema, self.live_schema, self.prev_schema]
        if any(not re.fullmatch(r"[a-z_][a-z0-9_]{0,57}", n) for n in names) or len(set(names)) < 3:
            raise ValueError(f"target_schema and live_schema must be different lower-case names, got {names[:2]}")
        return self

    @model_validator(mode="after")
    def _documents_need_document_rules(self) -> "Config":
        if self.source.kind == "postgres":
            if any(t.rows or t.target_key for t in self.tables):
                raise ValueError("rows and target_key are for MongoDB sources ([source] kind = \"mongodb\")")
            return self
        if not self.source.database:
            raise ValueError("a MongoDB source needs [source] database")
        for t in self.tables:
            if t.quarantine is not None:
                raise ValueError(f"{t.name}: quarantine isn't supported for MongoDB sources yet")
            if t.sample == "referenced":
                raise ValueError(f'{t.name}: sample = "referenced" isn\'t supported for MongoDB sources yet')
            if t.key != "_id":
                raise ValueError(f"{t.name}: a MongoDB table is keyed on _id (an integer)")
            if not t.target_key:
                raise ValueError(f"{t.name}: a MongoDB table needs target_key, the target column that holds the _id")
        if any(inv.source is not None for inv in self.invariants):
            raise ValueError("invariants with a source query need a Postgres source; use `expected` instead")
        return self

    @model_validator(mode="after")
    def _one_source_schema(self) -> "Config":
        if self.source.kind == "postgres" and len({t.source_table.split(".")[0] for t in self.tables}) > 1:
            raise ValueError("every source_table must be in the same source schema (one per config, for now)")
        return self

    @property
    def prev_schema(self) -> str:
        """Where the replaced live schema waits after a cutover, until it is rolled back or discarded."""
        return f"{self.live_schema}_prev"

    @property
    def source_schemas(self) -> list[str]:
        if self.source.kind == "mongodb":
            return [self.source.database]
        return sorted({t.source_table.split(".")[0] for t in self.tables})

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
