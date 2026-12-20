"""HTTP acceptance tests. Only synthetic records in the disposable QA cluster."""
from hashlib import sha256


def ok(response):
    assert response.status_code in (200, 201), response.status_code
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def grant(client, namespace, **options):
    body = dict(name="qa", read=[namespace], **options)
    token = ok(client.post("/v3/tokens", json=body))["token"]
    return {"Authorization": "Bearer " + token}


def commit(client, *ops, **options):
    return ok(client.post("/v3/commit", json=dict(ops=ops, **options)))


def test_intent_history_snapshot_and_resume(qa_http):
    c = qa_http
    start = ok(c.get("/v3/snapshot"))["seq"]
    idea = dict(namespace="ideas", id="draft", kind="intent", body="Сохранить текст")
    source = dict(namespace="ideas", id="source", body="Черновик")
    first = commit(c, idea, source, key="qa-first")
    assert commit(c, idea, source, key="qa-first") == first
    revision = dict(idea, expected=1, body="Сохранить текст и схему",
                    provenance={"source": "source", "version": 1})
    second = commit(c, revision)
    old = ok(c.get("/v3/records/draft", params={"at": first["seq"]}))
    assert old["body"] == idea["body"]
    history = ok(c.get("/v3/history/draft"))["items"]
    assert [r["version"] for r in history] == [1, 2]
    assert history[1]["provenance"] == revision["provenance"]
    assert history[1]["body"] == revision["body"]

    # A commit spans two records. Save the returned cursor, then resume at the same cutoff.
    params = dict(after=start, at=second["seq"], limit=1)
    page = ok(c.get("/v3/sync", params=params))
    assert page["seq"] == first["seq"]
    assert {r["id"] for r in page["items"]} == {"draft", "source"}
    params["after"] = page["seq"]
    next_page = ok(c.get("/v3/sync", params=params))
    assert next_page["items"] == [history[1]]
    assert next_page["seq"] == second["seq"]

    # Real delete erases all old versions but keeps one tombstone fact.
    deleted = commit(c, dict(namespace="ideas", id="draft", op="delete", expected=2))
    assert c.get("/v3/records/draft", params={"at": first["seq"]}).status_code == 404
    tombstone = ok(c.get("/v3/history/draft"))["items"]
    assert [r["version"] for r in tombstone] == [3]
    assert tombstone[0]["deleted"] and tombstone[0]["kind"] == "intent"
    assert tombstone[0]["body"] is None and tombstone[0]["title"] is None
    assert tombstone[0]["data"] == {} and tombstone[0]["provenance"] == {}
    assert tombstone[0]["actor"] == "owner" and tombstone[0]["seq"] == deleted["seq"]
    assert ok(c.get("/v3/records/draft"))["deleted"] is True
    assert [r["id"] for r in ok(c.get("/v3/records?namespace=ideas"))["items"]] == ["source"]
    tail = ok(c.get("/v3/sync", params={"after": next_page["seq"]}))
    assert tail["items"] == tombstone
    assert ok(c.get("/v3/sync", params={"after": tail["seq"]}))["items"] == []


def test_conflict_rolls_back_whole_batch(qa_http):
    c = qa_http
    original = dict(namespace="atomic", id="saved", expected=0)
    extra = dict(namespace="atomic", id="partial")
    before = commit(c, original)
    batch = dict(ops=[extra, original], key="qa-rollback")
    assert c.post("/v3/commit", json=batch).status_code == 409
    assert c.get("/v3/records/partial").status_code == 404
    assert ok(c.get("/v3/snapshot"))["seq"] == before["seq"]
    assert commit(c, extra, key="qa-rollback")["items"] == [{"id": "partial", "version": 1}]


def test_hidden_link_and_history(qa_http):
    c = qa_http
    marker = "quartzforest"
    commit(c, dict(namespace="hidden", id="private-end", title=marker),
           dict(namespace="public", id="visible", title=marker),
           dict(namespace="public", id="edge", source_id="visible",
                target_id="private-end", kind="link", title=marker))
    assert ok(c.get("/v3/records/edge"))["target_id"] == "private-end"
    reader = grant(c, "public")
    for rid in ("private-end", "edge"):
        assert c.get("/v3/records/" + rid, headers=reader).status_code == 404
        assert ok(c.get("/v3/history/" + rid, headers=reader))["items"] == []
    for response in (c.get("/v3/records", headers=reader),
                     c.get("/v3/sync", headers=reader),
                     c.get("/v3/timeline", headers=reader),
                     c.post("/v3/search", json={"q": marker}, headers=reader)):
        assert [r["id"] for r in ok(response)["items"]] == ["visible"]
    op = dict(namespace="public", id="visible", expected=1)
    assert c.post("/v3/commit", headers=reader, json={"ops": [op]}).status_code == 403


def test_private_file_and_forged_digest(qa_http):
    c = qa_http
    url = "/v3/files/private-blob"
    payload = b"fixture-v1"
    upload = ok(c.put(url, params={"namespace": "restricted"}, content=payload))
    assert upload["sha256"] == sha256(payload).hexdigest()
    ok(c.put(url, params={"namespace": "restricted", "expected": 1}, content=b"v2"))
    at = {"at": upload["seq"]}
    assert c.get(url, params=at).content == payload
    writer = grant(c, "open", write=["open"])
    for params in ({}, at):
        assert c.get(url, headers=writer, params=params).status_code == 404
    forged = dict(namespace="open", kind="file", id="copy", sha256=upload["sha256"])
    assert c.post("/v3/commit", json={"ops": [forged]}, headers=writer).status_code == 403
    assert c.get("/v3/files/copy").status_code == 404
    assert ok(c.get("/v3/history/private-blob", headers=writer))["items"] == []


def test_sync_evicts_hidden_revision(qa_http):
    c = qa_http
    reader = grant(c, "links")
    edge = dict(namespace="links", id="changing", kind="link", source_id="start", target_id="end")
    first = commit(c, dict(namespace="links", id="start"), dict(namespace="links", id="end"),
                   dict(namespace="elsewhere", id="hidden-target"), edge)
    assert ok(c.get("/v3/records/changing", headers=reader))["target_id"] == "end"
    hidden = commit(c, dict(edge, expected=1, target_id="hidden-target"))
    assert c.get("/v3/records/changing", headers=reader).status_code == 404
    delta = ok(c.get("/v3/sync", headers=reader, params={"after": first["seq"]}))
    assert delta["items"] == [dict(id="changing", namespace="links", version=2,
                                   seq=hidden["seq"], deleted=True, revoked=True)]
    commit(c, dict(edge, expected=2))
    restored = ok(c.get("/v3/sync", headers=reader, params={"after": delta["seq"]}))
    assert [r["version"] for r in restored["items"]] == [3]
    assert [r["version"] for r in ok(c.get(
        "/v3/history/changing", headers=reader))["items"]] == [1, 3]


def test_v1_version_identity_and_isolation(qa_http):
    c = qa_http
    batch = dict(key="qa-v1", ops=[dict(id="qa.type", kind="type", name="Версия 1")])
    first = ok(c.post("/v1/commits", json=batch))
    assert ok(c.post("/v1/commits", json=batch)) == {**first, "replayed": True}
    commit(c, dict(namespace="modern", id="v3-only"))
    update = dict(id="qa.type", expected=first["seq"], name="Версия 2")
    second = ok(c.post("/v1/commits", json=dict(key="qa-v1-next", ops=[update])))
    url = "/v1/records/qa.type"
    assert ok(c.get(url, params={"at": first["seq"]}))["name"] == "Версия 1"
    assert ok(c.get(url))["name"] == "Версия 2"
    assert [r["seq"] for r in ok(c.get(url + "/history"))["items"]] == [
        first["seq"], second["seq"]]
    assert c.get("/v1/records/v3-only").status_code == 404
    modern = grant(c, "modern")
    assert c.get(url, headers=modern).status_code == 401
    assert c.get("/v3/records/qa.type", headers=modern).status_code == 404


def test_table_view_aggregates_only_authorized_rows(qa_http):
    c = qa_http
    url = "/v3/tables/quantities"
    ok(c.post("/v3/tables", json=dict(id="quantities", namespace="grid", title="Количество",
                                      columns=[dict(name="n", type="integer", required=True)])))
    for rid, n in [("row-a", 5), ("row-b", 7)]:
        ok(c.post(url + "/rows", json=dict(id=rid, values={"n": n})))
    assert c.post(url + "/rows", json=dict(id="invalid", values={"n": True})).status_code == 422
    query = dict(aggregates=[dict(op="sum", column="n", alias="total")])
    ok(c.post(url + "/views", json=dict(id="summary", query=query)))
    body = {"view_id": "summary"}
    assert ok(c.post(url + "/query", json=body))["items"] == [{"total": 12}]
    reader = grant(c, "grid", ids=["quantities", "summary", "row-a"])
    assert ok(c.post(url + "/query", json=body, headers=reader))["items"] == [{"total": 5}]
    assert c.get("/v3/history/row-b", headers=reader).json()["items"] == []
