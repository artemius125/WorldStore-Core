"""Opt-in local PostgreSQL integration suite. Never reuse an application database."""
import os
import secrets
from contextlib import ExitStack, contextmanager
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


@contextmanager
def _database(admin, dsn):
    name = "qa_" + uuid4().hex
    ident = sql.Identifier(name)
    admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(ident))
    try:
        yield make_conninfo(dsn, dbname=name, hostaddr="127.0.0.1")
    finally:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(ident))


def pytest_configure(config):
    dsn = os.getenv("WS_QA_ADMIN")
    if not dsn:
        return
    params = conninfo_to_dict(dsn)
    if params.get("host") != "127.0.0.1" or "hostaddr" in params or "service" in params:
        raise pytest.UsageError("WS_QA_ADMIN must point to a disposable local PostgreSQL on 127.0.0.1")
    from ws import db

    stack = ExitStack()
    config.add_cleanup(stack.close)
    env = stack.enter_context(pytest.MonkeyPatch.context())
    admin = stack.enter_context(psycopg.connect(dsn, autocommit=True, hostaddr="127.0.0.1"))
    for name in ("WS_CORE_TEST_DSN", "WS_MIGRATE_TEST_URL", "WS_TIMELINE_TEST_DSN"):
        env.setenv(name, stack.enter_context(_database(admin, dsn)))

    username = "runner_" + uuid4().hex
    role = sql.Identifier(username)
    password = secrets.token_hex(32)
    admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}")
                  .format(role, sql.Literal(password)))
    stack.callback(admin.execute, sql.SQL("DROP ROLE {}").format(role))
    url = stack.enter_context(_database(admin, dsn))
    env.setenv("WS_ADMIN_DATABASE_URL", url)
    env.setenv("DATABASE_URL", make_conninfo(url, user=username, password=password))
    env.setenv("WS_INIT_SQL", "0")
    env.setenv("WS_API_TEST", "1")
    db.init_sql()
    with db.connect(admin=True) as conn:
        conn.execute(sql.SQL("""
            GRANT SELECT, INSERT ON ws_versions, ws_commits, ws_requests TO {r};
            GRANT SELECT ON ws_records TO {r};
            GRANT EXECUTE ON FUNCTION ws_erase_source(text) TO {r};
            GRANT EXECUTE ON FUNCTION ws_erase_record(text,text,bigint) TO {r};
            GRANT EXECUTE ON FUNCTION ws_file_orphans(text[]) TO {r};
            GRANT SELECT, UPDATE ON ws_clock TO {r};
            GRANT SELECT, INSERT, UPDATE ON ws_tokens TO {r};
            GRANT EXECUTE ON FUNCTION public.ws_text_candidates(text,text) TO {r};
        """).format(r=role))
        if conn.execute("SELECT to_regclass('ws_embeddings') AS t").fetchone()["t"]:
            conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ws_embeddings TO {}")
                         .format(role))
        elif os.getenv("WS_QA_REQUIRE_VECTOR") == "1":
            raise pytest.UsageError("Expected ws_embeddings. Install pgvector for the test cluster.")
    db.check_runtime()
    env.setenv("WS_TABLES_TEST_DSN", os.environ["DATABASE_URL"])
    env.setenv("WS_LEGACY_TEST_URL", os.environ["DATABASE_URL"])


@pytest.fixture
def empty_qa_db(monkeypatch, tmp_path):
    dsn = os.getenv("WS_QA_ADMIN")
    if not dsn:
        pytest.skip("set WS_QA_ADMIN for an additional disposable database")

    with psycopg.connect(dsn, autocommit=True, hostaddr="127.0.0.1") as admin:
        with _database(admin, dsn) as url:
            monkeypatch.setenv("WS_ADMIN_DATABASE_URL", url)
            monkeypatch.setenv("WS_FILES", str(tmp_path))
            yield


@pytest.fixture
def restore_db(empty_qa_db):
    from ws import db
    db.init_sql()


@pytest.fixture(scope="module")
def qa_http(tmp_path_factory):
    """Run the actual app with fresh storage, real authentication and enforced RLS."""
    if not os.getenv("WS_QA_ADMIN"):
        pytest.skip("set WS_QA_ADMIN to run HTTP acceptance tests")
    from fastapi.testclient import TestClient
    from ws.main import app

    root = tmp_path_factory.mktemp("ws-acceptance")
    owner = secrets.token_hex(32)
    with pytest.MonkeyPatch.context() as env:
        env.setenv("WS_PRIVATE_DIR", str(root))
        env.setenv("WS_OWNER_TOKEN_FILE", str(root / "owner.token"))
        env.setenv("WS_CLIENTS_FILE", str(root / "clients.json"))
        env.setenv("WS_FILES", str(root / "files"))
        (root / "owner.token").write_text(owner, encoding="ascii")
        with TestClient(app, headers={"Authorization": "Bearer " + owner}) as client:
            yield client
