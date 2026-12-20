"""Verify the old and new lexical paths on the same disposable records."""
from pathlib import Path

from psycopg import sql
from psycopg.conninfo import make_conninfo

from ws import core, db, search


def test_search_upgrade(empty_qa_db, monkeypatch):
    import os

    with db.connect(admin=True) as conn:
        database = conn.info.dbname
        for name in ("01_core.sql", "02_auth.sql", "03_search.sql", "06_erase.sql"):
            conn.execute((Path(db.__file__).parent / "sql" / name).read_text(encoding="utf-8-sig"),
                         prepare=False)
    monkeypatch.setenv("DATABASE_URL", make_conninfo(os.environ["DATABASE_URL"], dbname=database))
    with db.connect() as conn:
        role = sql.Identifier(conn.info.user)
    with db.connect(admin=True) as conn:
        conn.execute(sql.SQL("GRANT SELECT ON ws_records, ws_versions TO {}").format(role))
        writer = core.Actor("seed", ("*",), ("*",))
        core.commit(conn, writer, [
            dict(namespace="notes", id="a", title="Машинами running", kind="note"),
            dict(namespace="notes", id="b", title="Running", body="Машина"),
            dict(namespace="notes", id="c", data={"word": "running"}),
            dict(namespace="notes", id="link", title="running", target_id="hidden"),
            dict(namespace="private", id="hidden", title="running"),
            dict(namespace="notes", id="gone", title="running"),
        ])
        core.commit(conn, writer, [dict(namespace="notes", id="gone", op="delete")])

    def results(indexed):
        pages = []
        for actor in (writer, core.Actor("reader", ("notes",), ()),
                      core.Actor("limited", ("notes",), (), ("a", "link"))):
            with db.transaction({"actor": actor}) as conn:
                assert bool(search._has_candidates(conn)) == indexed
                assert conn.execute("SELECT row_security_active('ws_versions') AS ok").fetchone()["ok"]
                for mode in ("fts", "trigram", "hybrid"):
                    for params in (dict(q="running"), dict(q="машина"), dict(q="runnin"),
                                   dict(q="running", namespace="notes", limit=1, offset=1),
                                   dict(q="running", kind="note"), dict(q="missing")):
                        pages.append(search.search(conn, search.Search(mode=mode, **params)))
        return pages

    original = results(False)
    assert len(original[0]) == 5
    db.init_sql()
    assert results(False) == original  # No implicit EXECUTE grant to PUBLIC.
    with db.connect(admin=True) as conn:
        conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION public.ws_text_candidates(text,text) TO {}")
                     .format(role))
    assert results(True) == original
    db.init_sql()
    assert results(True) == original
