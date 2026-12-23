"""Profile a MongoDB source: every collection of one database, read with the read-only URI.

Documents are streamed in batches and folded into per-path counters; no collection is held in memory.
A collection above SAMPLE_ABOVE documents is profiled from a $sample of SAMPLE_DOCUMENTS, and the
profile says so. Paths use the connector's notation: `address.city`, and `payments[]` for the
elements of an array (`payments[].amount`).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import Counter
from typing import Any

from amigo.connectors.mongodb import BATCH, _kind

SAMPLE_ABOVE = 50_000
SAMPLE_DOCUMENTS = 20_000
LOW_CARDINALITY = 20
TOP_VALUES = 10
NUMBER = re.compile(r"^\s*[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)\s*$")


class _Path:
    """Counters for one path. Values are seen only to count them; at most LOW_CARDINALITY + 1 hashes are kept,
    which says whether the path is low-cardinality without keeping values."""

    def __init__(self):
        self.present = 0
        self.sensitive = False
        self.types: Counter = Counter()
        self.number_min = self.number_max = None
        self.date_min = self.date_max = None
        self.len_min = self.len_max = None
        self.array_min = self.array_max = None
        self.empty = self.padded = self.numeric_like = self.not_lowercase = 0
        self.hashes: set[str] = set()
        self.values: Counter = Counter()  # only when top values are on, and only while low-cardinality

    def add(self, v: Any, keep_values: bool, sensitive: bool = False) -> None:
        self.present += 1
        kind = _kind(v)
        self.types[kind] += 1
        self.sensitive = sensitive
        if sensitive:  # a tagged path: its type only, nothing computed from its values
            return
        if kind in ("int", "double"):
            self.number_min = v if self.number_min is None else min(self.number_min, v)
            self.number_max = v if self.number_max is None else max(self.number_max, v)
        elif kind == "date":
            d = v if v.tzinfo else v.replace(tzinfo=dt.UTC)
            self.date_min = d if self.date_min is None else min(self.date_min, d)
            self.date_max = d if self.date_max is None else max(self.date_max, d)
        elif kind == "string":
            n = len(v)
            self.len_min = n if self.len_min is None else min(self.len_min, n)
            self.len_max = n if self.len_max is None else max(self.len_max, n)
            self.empty += v == ""
            self.padded += v != v.strip()
            self.numeric_like += bool(NUMBER.match(v))
            self.not_lowercase += v != v.lower()
        elif kind == "array":
            n = len(v)
            self.array_min = n if self.array_min is None else min(self.array_min, n)
            self.array_max = n if self.array_max is None else max(self.array_max, n)
        if kind in ("object", "array"):
            return
        if len(self.hashes) <= LOW_CARDINALITY:
            self.hashes.add(hashlib.sha256(f"{kind}:{v!r}".encode()).hexdigest())
            if keep_values:
                self.values[str(v)] += 1
        else:
            self.values.clear()

    def summary(self, documents: int, top_values: bool) -> dict:
        if self.sensitive:
            return {"types": dict(sorted(self.types.items())), "sensitive": True}
        out: dict[str, Any] = {"present": self.present, "missing_rate": None,
                               "types": dict(sorted(self.types.items()))}
        out["null_rate"] = round(self.types.get("null", 0) / self.present, 4) if self.present else 0.0
        if self.number_min is not None:
            out["min"], out["max"] = self.number_min, self.number_max
        if self.date_min is not None:
            out["min"], out["max"] = _iso(self.date_min), _iso(self.date_max)
        if self.len_min is not None:
            out["length"] = {"min": self.len_min, "max": self.len_max}
            out.update(empty=self.empty, padded=self.padded, numeric_like=self.numeric_like,
                       not_lowercase=self.not_lowercase)
        if self.array_min is not None:
            out["array_length"] = {"min": self.array_min, "max": self.array_max}
        scalar = sum(n for k, n in self.types.items() if k not in ("object", "array"))
        out["low_cardinality"] = bool(scalar) and len(self.hashes) <= LOW_CARDINALITY and len(self.hashes) < scalar
        out["distinct"] = len(self.hashes) if len(self.hashes) <= LOW_CARDINALITY else None
        if top_values and out["low_cardinality"] and self.values:
            out["top_values"] = [{"value": v, "count": n} for v, n in
                                 sorted(self.values.items(), key=lambda x: (-x[1], x[0]))[:TOP_VALUES]]
        return out


def _iso(d: dt.datetime) -> str:
    return d.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def _walk(value: Any, prefix: str, paths: dict[str, _Path], keep_values, seen: set[str],
          tagged=lambda path: False) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            _add(path, v, paths, keep_values, seen, tagged)
            _walk(v, path, paths, keep_values, seen, tagged)
    elif isinstance(value, list):
        for v in value:
            _add(f"{prefix}[]", v, paths, keep_values, seen, tagged)
            _walk(v, f"{prefix}[]", paths, keep_values, seen, tagged)


def _add(path, v, paths, keep_values, seen, tagged=lambda path: False) -> None:
    secret = tagged(path)
    paths.setdefault(path, _Path()).add(v, keep_values(path) and not secret, sensitive=secret)
    seen.add(path)


def profile_database(db, top_values: bool = False, allowed=lambda collection, path: True,
                     tagged=lambda collection, path: False) -> list[dict]:
    """One entry per collection of `db` (a pymongo Database). `allowed(collection, path)`: may that path
    get top values. `tagged(collection, path)`: the contract marks it (or a path above it) sensitive, so
    it gets its types only: no value stats are computed for it."""
    out = []
    for name in sorted(db.list_collection_names()):
        if name.startswith("system."):
            continue
        out.append(_profile_collection(db[name], top_values, allowed, tagged))
    return out


def _profile_collection(coll, top_values: bool, allowed, tagged=lambda collection, path: False) -> dict:
    count = coll.count_documents({})
    sampled = count > SAMPLE_ABOVE
    docs = (coll.aggregate([{"$sample": {"size": SAMPLE_DOCUMENTS}}], batchSize=BATCH) if sampled
            else coll.find().sort("_id", 1).batch_size(BATCH))
    paths: dict[str, _Path] = {}
    documents = 0
    id_types: Counter = Counter()
    document_paths: Counter = Counter()  # documents in which each top-level-reachable path appears
    def keep(path: str) -> bool:
        return top_values and allowed(coll.name, path)

    for doc in docs:
        documents += 1
        id_types[_kind(doc.get("_id"))] += 1
        seen: set[str] = set()
        _walk(doc, "", paths, keep, seen, lambda path: tagged(coll.name, path))
        document_paths.update(seen)
    fields = {}
    for path in sorted(paths):
        summary = paths[path].summary(documents, top_values)
        if "[]" not in path and not summary.get("sensitive"):
            summary["missing_rate"] = round(1 - document_paths[path] / documents, 4) if documents else 0.0
        fields[path] = summary
    ids = paths.get("_id")
    return {
        "name": coll.name, "row_count": count, "row_count_estimated": False, "sampled": sampled,
        "sample_rows": documents if sampled else None,
        "id_types": dict(id_types),
        "key_candidates": ["_id"] if ids and ids.present == documents else [],
        "chunkable": set(id_types) == {"int"},
        "fields": fields,
    }
