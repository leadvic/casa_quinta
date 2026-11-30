"""Acceso a PostgreSQL (psycopg 3)."""
from __future__ import annotations

import time
from importlib import resources

import psycopg
from psycopg.rows import dict_row

from . import log
from .settings import settings

_log = log.get("db")


def connect(autocommit: bool = True, retries: int = 30) -> psycopg.Connection:
    """Conexión nueva; reintenta mientras la base termina de arrancar."""
    last: Exception | None = None
    for _ in range(retries):
        try:
            return psycopg.connect(settings.database_url, autocommit=autocommit, row_factory=dict_row)
        except psycopg.OperationalError as e:  # base aún no lista
            last = e
            time.sleep(2)
    raise RuntimeError(f"No se pudo conectar a PostgreSQL: {last}")


def migrate() -> None:
    sql = resources.files("app").joinpath("schema.sql").read_text(encoding="utf-8")
    with connect() as conn:
        # Evita que dos contenedores apliquen el esquema a la vez.
        conn.execute("SELECT pg_advisory_lock(424242)")
        try:
            conn.execute(sql)
        finally:
            conn.execute("SELECT pg_advisory_unlock(424242)")
    _log.debug("esquema aplicado")
