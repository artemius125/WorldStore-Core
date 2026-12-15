"""Synchronous connections, one transaction per operation."""
import os
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


def connect(*, admin=False):
    url = (os.getenv("WS_ADMIN_DATABASE_URL") if admin else None) or os.environ["DATABASE_URL"]
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=10)


@contextmanager
def transaction(user):
    from ws.core import bind
    with connect() as conn:
        bind(conn, user["actor"])
        yield conn


def init_sql():
    scripts = sorted(Path(__file__).with_name("sql").glob("*.sql"))
    if not scripts:
        raise RuntimeError("Missing SQL schema")
    with connect(admin=True) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(3018137419)")
        for script in scripts:
            conn.execute(script.read_text(encoding="utf-8-sig"), prepare=False)


def check_runtime():
    with connect() as conn:
        row = conn.execute("""
            SELECT rolsuper OR rolbypassrls AS unsafe,
                   row_security_active('ws_versions') AS protected
            FROM pg_roles WHERE rolname=current_user
        """).fetchone()
        if not row or row["unsafe"] or not row["protected"]:
            raise RuntimeError("Runtime must enforce row-level security")


if __name__ == "__main__":
    init_sql()
