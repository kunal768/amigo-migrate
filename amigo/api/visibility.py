"""What people see in API responses. Same column tiers as model prompts: a
tagged sensitive column is only ever shown as a description, for every role.
Quoted literals in SQL error messages can't be traced to a column, so they are
described too. (Revealing tagged values to a role is listed under Later.)"""

import copy

from amigo.checker.config import Config
from amigo.orchestrator.feedback import Exposure, Masker, describe


def _tagged(cfg: Config, table: str | None) -> set[str]:
    for t in cfg.tables:
        if t.name == table:
            return t.sensitive_columns()
    return {c.name for t in cfg.tables for c in t.columns if c.sensitive}  # unknown table: hide every tagged name


def sample(cfg: Config, table: str | None, s: dict) -> dict:
    tagged = _tagged(cfg, table)
    out = dict(s)
    for side in ("source", "target"):
        row = s.get(side)
        if isinstance(row, dict):
            out[side] = {col: describe(v) if col in tagged else v for col, v in row.items()}
    return out


def failure(cfg: Config, table: str | None, f: dict) -> dict:
    f = copy.deepcopy(f)
    f["samples"] = [sample(cfg, table, s) for s in f.get("samples") or []]
    if f.get("message"):
        f["message"] = sql_error(cfg, f["message"])
    return f


def report(cfg: Config, rep: dict | None) -> dict | None:
    if rep is None:
        return None
    rep = copy.deepcopy(rep)
    for check in rep.get("checks", []):
        check["failures"] = [failure(cfg, check.get("table"), f) for f in check.get("failures", [])]
    return rep


def chunk(cfg: Config, row: dict) -> dict:
    row = dict(row)
    if row.get("failure"):
        row["failure"] = {name: failure(cfg, row.get("table_name"), f) for name, f in row["failure"].items()}
    if row.get("error"):
        row["error"] = sql_error(cfg, row["error"])
    return row


def sql_error(cfg: Config, message: str) -> str:
    """People get the 'raw' tier: real values except anything that could be tagged. Quoted text
    is shown only if it is a name from the run's config; anything else could be a value."""
    return Exposure("raw", cfg, Masker(), identifiers=config_names(cfg)).first_line_error(message)


def config_names(cfg: Config) -> frozenset[str]:
    """Schema, table and column names the config itself uses (never its SQL expressions)."""
    names = {cfg.target_schema, "amigo_landing", *cfg.quarantine_table.split("."), cfg.quarantine_table}
    for t in cfg.tables:
        schema, _, table = t.source_table.rpartition(".")
        names |= {t.name, f"{cfg.target_schema}.{t.name}", t.source_table, schema, table, f"amigo_landing.{table}"}
        names |= {c.name for c in t.columns} | {f"{cfg.target_schema}.{t.name}.{c.name}" for c in t.columns}
        names.add(t.key)
    return frozenset(names)
