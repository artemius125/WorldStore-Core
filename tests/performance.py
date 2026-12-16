"""Opt-in synthetic HTTP timings. Run alone via pytest with WS_QA_ADMIN."""
import os
from statistics import median
from time import perf_counter

import pytest

from ws import core, db, search


class Explain:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, query, params=None):
        if params is None:
            return self.conn.execute(query)
        return self.conn.execute("EXPLAIN (COSTS OFF) " + query, params)


@pytest.mark.skipif(os.getenv("WS_QA_SCALE") != "1", reason="opt-in 100k benchmark")
def test_scale(qa_http):
    """Run separately on an empty QA database. Keep setup outside the timings."""
    actor = core.Actor("bench", ("*",), ("*",))
    payload = {"q": "quartzforest", "limit": 40}
    previous = 0
    for total in (10000, 50000, 100000):
        with db.connect() as conn:
            for start in range(previous, total, 250):
                ops = [dict(id=f"scale-{i:06}", namespace="bench", kind="note",
                            title=f"Example {i}", expected=0,
                            body="Synthetic " * 20 + ("quartzforest" if i % 25 == 0 else ""))
                       for i in range(start, start + 250)]
                core.commit(conn, actor, ops)
                conn.commit()
        previous = total
        with db.connect(admin=True) as conn:
            conn.autocommit = True
            conn.execute("VACUUM (ANALYZE) ws_versions, ws_timeline")
        print("ready", total, flush=True)
        with db.transaction({"actor": actor}) as conn:
            for line in search.search(Explain(conn), search.Search(**payload)):
                print(line["QUERY PLAN"][:140], flush=True)
        for path, body in [("/v3/records/scale-000001", None), ("/v3/ui/feed", {}),
                           ("/v3/search", payload)]:
            times = []
            for _ in range(4):
                begin = perf_counter()
                r = qa_http.get(path) if body is None else qa_http.post(path, json=body)
                times.append(1000 * (perf_counter() - begin))
                assert r.status_code == 200
                if body is not None:
                    assert len(r.json()["items"]) == 40
                if body == payload:
                    assert [row["id"] for row in r.json()["items"]] == [
                        f"scale-{i:06}" for i in range(0, 1000, 25)]
            print(total, path, "ms", [round(x, 1) for x in times],
                  "median", round(median(times[1:]), 1), flush=True)


def test_selectivity(qa_http, monkeypatch):
    """Compare the same search with and without the SQL helper."""
    actor = core.Actor("bench", ("*",), ("*",))
    with db.connect() as conn:
        for start in range(0, 5000, 250):
            core.commit(conn, actor, [
                dict(id=f"word-{i}", namespace="selectivity", expected=0,
                            body="Synthetic " * 20 + ("quartzforest" if i % 25 == 0 else ""))
                for i in range(start, start + 250)])
    with db.connect(admin=True) as conn:
        conn.autocommit = True
        conn.execute("VACUUM (ANALYZE) ws_versions, ws_timeline")
    for q in ("nonexistentword", "quartzforest", "synthetic"):
        expected = None
        for indexed in (False, True):
            times = []
            with monkeypatch.context() as patch:
                if not indexed:
                    patch.setattr(search, "_has_candidates", lambda conn: False)
                for _ in range(4):
                    begin = perf_counter()
                    response = qa_http.post("/v3/search", json={"q": q, "limit": 40})
                    times.append(1000 * (perf_counter() - begin))
                    assert response.status_code == 200
                    if expected is None:
                        expected = response.json()
                    assert response.json() == expected
            print(q, indexed, "median ms", round(median(times[1:]), 1), flush=True)


def test_timings(qa_http):
    client = qa_http
    for start in range(0, 5000, 250):
        ops = [dict(id=f"bench-{i}", namespace="bench", kind="note",
                    title=f"Example {i}", body="Synthetic " * 20 + ("quartzforest" if i % 25 == 0 else ""))
               for i in range(start, start + 250)]
        response = client.post("/v3/commit", json={"ops": ops})
        assert response.status_code == 200
        if start + 250 not in (1000, 5000):
            continue
        for path, body in [("/v3/records/bench-1", None), ("/v3/ui/feed", {}),
                           ("/v3/search", {"q": "quartzforest", "limit": 40})]:
            times = []
            for _ in range(6):
                begin = perf_counter()
                response = client.get(path) if body is None else client.post(path, json=body)
                times.append(1000 * (perf_counter() - begin))
                assert response.status_code == 200
                if body is not None:
                    assert len(response.json()["items"]) == 40
            print(start + 250, path, "median ms", round(median(times[1:]), 1))
