"""The MigrationBench datasets, by name, and the one place a contract's sensitive tags may be dropped.

CLAUDE.md: tables with tagged columns go only to endpoints marked `internal`. The bench datasets are
public sample data (Pagila, Chinook) and Amigo's synthetic demo, none of it about real people, so
`amigo bench` may run them on other endpoints with the tags dropped from that run's contract, in
memory. The orchestrator calls `strip_tags` only for a run that `amigo bench` started (started_by
"bench:..."), on one of these datasets, on an endpoint not marked internal; nothing else may.

No imports beyond the checker's config model: the orchestrator imports this module.
"""

from __future__ import annotations

from amigo.checker.config import Config

# dataset -> (source kind, the Postgres schema or MongoDB database every table of its contract reads)
SOURCES: dict[str, tuple[str, str]] = {
    "demo-planted": ("postgres", "legacy"),
    "pagila": ("postgres", "pagila"),
    "chinook": ("postgres", "chinook"),
    "pagila-mongo": ("mongodb", "pagila"),
}
STARTED_BY = "bench:"
REASON = ("MigrationBench dataset {dataset}: public sample data or Amigo's synthetic demo, none of it about "
          "real people; the tags are dropped for an endpoint not marked internal (CLAUDE.md)")


class StripRefused(ValueError):
    pass


def reads_only(cfg: Config, dataset: str) -> bool:
    """Every table of the contract reads the dataset's own source, and nothing else."""
    kind, where = SOURCES[dataset]
    if cfg.source.kind != kind:
        return False
    if kind == "mongodb":
        return cfg.source.database == where
    return all(t.source_table.split(".", 1)[0] == where and "." in t.source_table for t in cfg.tables)


def strip_tags(cfg: Config, dataset: str, started_by: str, locality: str) -> Config:
    """The contract without sensitive tags, for one bench run. Refused unless every condition holds."""
    if not started_by.startswith(STARTED_BY):
        raise StripRefused("only `amigo bench` may drop a contract's sensitive tags")
    if dataset not in SOURCES:
        raise StripRefused(f"{dataset!r} is not a MigrationBench dataset ({', '.join(SOURCES)})")
    if locality == "internal":
        raise StripRefused("an internal endpoint keeps the sensitive tags")
    if not reads_only(cfg, dataset):
        raise StripRefused(f"the contract reads more than the {dataset} dataset's source")
    tables = [t.model_copy(update={"columns": [c.model_copy(update={"sensitive": False}) for c in t.columns]})
              for t in cfg.tables]
    return cfg.model_copy(update={"tables": tables})
