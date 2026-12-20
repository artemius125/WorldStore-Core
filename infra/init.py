"""One-off admin job. Never supply the admin URL to uvicorn."""
from os import environ
from urllib.parse import urlsplit

from psycopg import sql

from ws.db import check_runtime, connect, init_sql

if __name__ == "__main__":
    with connect(admin=True) as db:
        if db.execute("SELECT 1 FROM pg_roles WHERE rolname='ws'").fetchone() is None:
            db.execute(sql.SQL("CREATE ROLE ws LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}")
                       .format(sql.Literal(urlsplit(environ["DATABASE_URL"]).password)))
        db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        db.execute("CREATE EXTENSION IF NOT EXISTS vector")
    if environ.get("WS_ROLE_ONLY") != "1":
        init_sql()
        with connect(admin=True) as db:
            db.execute("""
                GRANT SELECT, INSERT ON ws_versions, ws_commits, ws_requests TO ws;
                GRANT SELECT ON ws_records TO ws;
                GRANT EXECUTE ON FUNCTION ws_erase_source(text) TO ws;
                GRANT EXECUTE ON FUNCTION ws_erase_record(text,text,bigint) TO ws;
                GRANT EXECUTE ON FUNCTION ws_file_orphans(text[]) TO ws;
                GRANT SELECT, UPDATE ON ws_clock TO ws;
                GRANT SELECT, INSERT, UPDATE ON ws_tokens TO ws;
                GRANT EXECUTE ON FUNCTION public.ws_text_candidates(text,text) TO ws;
            """)
            if db.execute("SELECT to_regclass('ws_embeddings') AS t").fetchone()["t"]:
                db.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ws_embeddings TO ws")
        check_runtime()
