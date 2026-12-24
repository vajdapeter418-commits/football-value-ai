"""Private PostgreSQL storage for a single Radar owner."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3

import certifi
from psycopg import Connection, OperationalError
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .core import SCHEMA, Store
from .watch import CREATE_WATCH


class Transaction:
    """Adapt shared SQLite statements to psycopg and serialize short claims."""
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        if sql == "BEGIN IMMEDIATE":
            return self.conn.execute("SELECT pg_advisory_xact_lock(84712061)")
        return self.conn.execute(sql.replace("?", "%s"), params)

    def executemany(self, sql, rows):
        cursor = self.conn.cursor()
        cursor.executemany(sql.replace("?", "%s"), rows)
        return cursor


class RadarConnection(Connection):
    @classmethod
    def connect(cls, *args, **kwargs):
        # The pool logs connection failures before callers see a PoolTimeout.
        try:
            return super().connect(*args, **kwargs)
        except OperationalError as exc:
            detail = str(exc).lower()
            if "certificate verify failed" in detail:
                reason = "certificate verification failed"
            elif "does not match host" in detail:
                reason = "certificate hostname mismatch"
            elif "root certificate" in detail:
                reason = "cannot load root certificates"
            else:
                reason = "connection failed"
            raise OperationalError(
                f"Radar PostgreSQL {reason} (sslmode=verify-full, CA=certifi)"
            ) from None


class CloudStore(Store):
    def __init__(self, url, legacy_path):
        self.pool = ConnectionPool(
            url, connection_class=RadarConnection, open=True, min_size=0, max_size=6, timeout=12,
            kwargs=dict(row_factory=dict_row, sslmode="verify-full", sslrootcert=certifi.where(), connect_timeout=8,
                        prepare_threshold=None),
        )
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE SCHEMA IF NOT EXISTS odds_radar")
                db.execute("REVOKE ALL ON SCHEMA odds_radar FROM PUBLIC")
                schema = SCHEMA.replace("id INTEGER PRIMARY KEY", "id BIGSERIAL PRIMARY KEY")
                for statement in schema.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute(CREATE_WATCH)
                db.execute("CREATE TABLE IF NOT EXISTS initialization (imported BOOLEAN NOT NULL)")
                if not db.execute("SELECT * FROM initialization").fetchone():
                    imported = import_local(db, Path(legacy_path))
                    db.execute("INSERT INTO initialization VALUES (?)", (imported,))
        except Exception:
            self.pool.close()
            raise

    @contextmanager
    def connect(self):
        with self.pool.connection() as conn:
            conn.execute("SET LOCAL search_path TO odds_radar, pg_catalog")
            yield Transaction(conn)


def import_local(db, path):
    """One consistent read-only snapshot, committed with the initialization marker."""
    tables = ("events", "observations", "observation_times", "usage", "meta", "attempts", "radar_watch")
    if not path.is_file() or any(db.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()
                                 for t in tables):
        return False
    source = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        source.execute("BEGIN")
        for table in tables:
            if table in ("radar_watch", "observation_times") and not source.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                continue
            columns = "day,scope,ts,charged,status" if table == "usage" else "*"
            rows = source.execute(f"SELECT {columns} FROM {table}")
            target = "usage(day,scope,ts,charged,status)" if table == "usage" else table
            marks = ",".join("?" for _ in rows.description)
            while batch := rows.fetchmany(1000):
                db.executemany(f"INSERT INTO {target} VALUES ({marks})", batch)
        return True
    finally:
        source.close()
