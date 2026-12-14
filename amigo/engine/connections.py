"""Connections the engine opens. Destination writes use amigo_writer; every
read (source, checker) uses amigo_reader. All sessions run in UTC so the
checker's normalization sees the same timestamps everywhere."""

import psycopg

from amigo import settings

APP_NAME = "amigo-engine"
DESTINATIONS = ("staging", "target")


def write_dsn(db: str) -> str:
    if db == "target":
        return settings.target_write_dsn()
    if db == "staging":
        return settings.staging_dsn()
    raise ValueError(f"unknown destination {db!r}; expected one of {DESTINATIONS}")


def read_dsn(db: str) -> str:
    if db == "target":
        return settings.target_read_dsn()
    if db == "staging":
        return settings.staging_read_dsn()
    raise ValueError(f"unknown destination {db!r}; expected one of {DESTINATIONS}")


def connect_writer(db: str, autocommit: bool = False) -> psycopg.Connection:
    return psycopg.connect(
        write_dsn(db), autocommit=autocommit, application_name=APP_NAME, options="-c TimeZone=UTC"
    )


def connect_source() -> psycopg.Connection:
    """Autocommit, read-only reader on the source: one short snapshot per query."""
    return psycopg.connect(
        settings.source_dsn(), autocommit=True, application_name=APP_NAME, options="-c TimeZone=UTC"
    )


def connect_reader(db: str) -> psycopg.Connection:
    """amigo_reader on a destination: for status pages and the checker."""
    return psycopg.connect(read_dsn(db), autocommit=True, application_name=APP_NAME, options="-c TimeZone=UTC")
