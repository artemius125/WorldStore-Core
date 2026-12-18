"""Same-origin UI. All data routes use the regular principal and RLS."""
from pathlib import Path
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from . import core
from .auth import principal
from .db import transaction

router = APIRouter()
STATIC = Path(__file__).parent / "static"
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}

SECTION_TITLES = {"Document": "Документы", "BankExpenseExport": "Банковские выгрузки"}
SECTION_ORDER = {"Document": 0, "BankExpenseExport": 1}
TECHNICAL_FIELDS = {
    "ontology_version", "source_folder", "sha256", "file_id",
    "source_relative_path", "attachments", "source_pages",
}
HIDDEN_NAMESPACES = {"journal", "legacy", "ontology"}
HIDDEN_KINDS = {"link", "file"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _human_namespace(value):
    return (isinstance(value, str) and bool(value)
            and value not in HIDDEN_NAMESPACES
            and not value.startswith("ontology."))


def _human_kind(value):
    return (isinstance(value, str) and bool(value)
            and value not in HIDDEN_KINDS
            and not value.startswith(("ontology.", "journal.", "ws.")))


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


@router.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", headers=HEADERS)


@router.get("/admin", include_in_schema=False)
def admin_page():
    return RedirectResponse("/?page=state", status_code=303, headers=HEADERS)


@router.get("/ui/{name}", include_in_schema=False)
def asset(name: str):
    if name == "secrets.js":
        path = STATIC.parents[1] / "client/vault/secrets.js"
    elif name in {"app.js", "app.css", "favicon.svg"}:
        path = STATIC / name
    else:
        raise HTTPException(404)
    if not path.is_file():
        raise HTTPException(404)
    media = "text/css" if name.endswith(".css") else "image/svg+xml" if name.endswith(".svg") else "text/javascript"
    return FileResponse(path, headers=HEADERS, media_type=media)


class Feed(BaseModel):
    namespace: str | None = None
    kind: str | None = None
    related: str | None = None
    offset: int = Field(default=0, ge=0)


@router.post("/v3/ui/feed")
def feed(query: Feed, user=Depends(principal)):
    clauses = ["NOT deleted", "namespace <> 'journal'"]
    args = []
    for key in ("namespace", "kind"):
        value = getattr(query, key)
        if value:
            clauses.append(key + " = %s")
            args.append(value)
    if query.related:
        clauses.append("(source_id = %s OR target_id = %s)")
        args.extend([query.related, query.related])
    # Read a small slice in index order, then sort the complete boundary
    # commit by ascending id. Fall back if history or filtering thins it out.
    initial = not args and query.offset == 0
    with transaction(user) as conn:
        select = (
            "SELECT id, namespace, kind, title, "
            "left(CASE WHEN namespace='legacy' THEN coalesce(nullif(body,''), "
            "data->>'text', CASE WHEN jsonb_typeof(data->'value')='object' "
            "THEN data->'value'->>'text' ELSE data->>'value' END) "
            "ELSE body END, 180) AS body, "
            "CASE WHEN namespace='legacy' THEN data->>'recorded' END AS recorded, version, "
            "seq, source_id, target_id FROM "
        )

        def page(source):
            return conn.execute(
                select + source + " WHERE " + " AND ".join(clauses)
                + " ORDER BY seq DESC, id LIMIT 40 OFFSET %s",
                [*args, query.offset],
            ).fetchall()

        if initial:
            clauses.append("seq=ws_head_at(id,namespace,9223372036854775807)")
            rows = page("(SELECT * FROM ws_versions ORDER BY seq DESC "
                        "FETCH FIRST 64 ROWS WITH TIES) recent")
            clauses.pop()
        if not initial or len(rows) < 40:
            rows = page("ws_records")
    return {"items": rows}


# Human-readable library routes. They read ontology.type definitions and only
# instances of active types through the regular principal and PostgreSQL RLS.

def _iter_records(conn, actor, namespace, kind):
    after = ""
    seen = 0
    while seen < 20000:
        page = core.search(conn, actor, namespace=namespace or None, kind=kind,
                           limit=1000, after=after)
        if not page:
            break
        for row in page:
            yield row
        seen += len(page)
        if len(page) < 1000:
            break
        after = page[-1]["id"]


def _definitions(conn, actor):
    candidates = {}
    ambiguous = set()
    for row in _iter_records(conn, actor, "ontology", "ontology.type"):
        data = row.get("data") if isinstance(row.get("data"), dict) else {}
        usage = data.get("usage")
        if usage not in (None, "active"):
            continue
        name = data.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        storage_kind = data.get("storage_kind") or name
        namespace = data.get("storage_namespace")
        if not _human_kind(storage_kind) or not _human_kind(name):
            continue
        if not _human_namespace(namespace):
            continue
        title = _text(data.get("section_title")) or _text(data.get("title_ru")) or name
        title = SECTION_TITLES.get(name) or title
        description = _text(data.get("description")) or _text(row.get("body")) or ""
        entry = {
            "key": name,
            "title": str(title),
            "type": name,
            "storage_kind": storage_kind,
            "namespace": namespace,
            "description": description,
        }
        if name in candidates:
            if candidates[name]["storage_kind"] != storage_kind or candidates[name]["namespace"] != namespace:
                ambiguous.add(name)
            continue
        candidates[name] = entry
    defs = [entry for name, entry in candidates.items() if name not in ambiguous]
    defs.sort(key=lambda d: (SECTION_ORDER.get(d["key"], 50), d["title"].casefold()))
    return defs


def _all_text(value, out):
    if value is None:
        return
    if isinstance(value, str):
        out.append(value)
        if DATE_RE.match(value):
            year, month, day = value.split("-")
            out.append(f"{day}.{month}.{year}")
        return
    if isinstance(value, dict):
        for item in value.values():
            _all_text(item, out)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _all_text(item, out)
        return
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        out.append(str(value))


def _sanitize_attachments(raw):
    if not isinstance(raw, list):
        return []
    result = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        file_id = item.get("file_id")
        if not isinstance(file_id, str) or not file_id.strip():
            continue
        title = _text(item.get("title")) or "Файл"
        size = item.get("bytes")
        clean = {
            "id": file_id,
            "title": title,
            "bytes": size if type(size) is int and size >= 0 else None,
        }
        for key in ("month", "order"):
            value = item.get(key)
            if type(value) is int and value >= 0:
                clean[key] = value
        result.append((item.get("order"), item.get("month"), index, clean))
    result.sort(key=lambda row: (
        row[0] if type(row[0]) is int else 10**9,
        row[1] if type(row[1]) is int else 10**9,
        row[2],
    ))
    return [row[3] for row in result]


def _clean_fields(value):
    if isinstance(value, dict):
        return {
            key: _clean_fields(item) for key, item in value.items()
            if key not in TECHNICAL_FIELDS
        }
    if isinstance(value, list):
        return [_clean_fields(item) for item in value]
    return value


def _sanitize_record(record, definition):
    data = record.get("data") if isinstance(record.get("data"), dict) else {}
    attachments = _sanitize_attachments(data.get("attachments"))
    title = _text(data.get("title_ru")) or _text(record.get("title")) or definition["title"]
    item = {
        "ref": record["id"],
        "type": definition["key"],
        "sectionKey": definition["key"],
        "sectionTitle": definition["title"],
        "title": title,
        "at": record.get("seq"),
        "attachments": attachments,
    }
    key = definition["key"]
    if key == "Document":
        page_count = data.get("page_count")
        summary = _text(data.get("summary")) or ""
        item.update({
            "layout": "document",
            "description": summary or _text(record.get("body")) or "",
            "summary": summary,
            "doc_type": _text(data.get("doc_type")),
            "doc_type_label": _text(data.get("doc_type_label")) or _text(data.get("doc_type")) or "Документ",
            "page_count": page_count if type(page_count) is int and page_count >= 0 else None,
            "notes": _text(data.get("notes")),
            "fields": _clean_fields(data.get("fields")) if isinstance(data.get("fields"), dict) else {},
        })
    elif key == "BankExpenseExport":
        year = data.get("year")
        file_count = data.get("file_count")
        item.update({
            "layout": "bank",
            "description": _text(record.get("body")) or _text(data.get("description")) or "",
            "bank": _text(data.get("bank")),
            "year": year if type(year) is int else None,
            "file_count": file_count if type(file_count) is int and file_count >= 0 else len(attachments),
            "fields": {},
        })
    else:
        fields = {}
        if isinstance(data.get("fields"), dict):
            fields.update(_clean_fields(data["fields"]))
        for name, value in data.items():
            if name in TECHNICAL_FIELDS or name in ("title_ru", "fields") or name in HIDDEN_KINDS:
                continue
            fields.setdefault(name, _clean_fields(value))
        item.update({
            "layout": "generic",
            "description": _text(record.get("body")) or _text(data.get("summary")) or _text(data.get("description")) or "",
            "summary": _text(data.get("summary")) or "",
            "doc_type_label": _text(data.get("doc_type_label")) or definition["title"],
            "fields": fields,
        })
    return item


def _load_library(conn, actor, type_key=None, include_items=True):
    definitions = _definitions(conn, actor)
    by_key = {d["key"]: d for d in definitions}
    if type_key is not None and type_key not in by_key:
        raise HTTPException(404, "unknown_type")
    sections = []
    items = []
    for definition in definitions:
        rows = [
            row for row in _iter_records(conn, actor, definition["namespace"], definition["storage_kind"])
            if _human_kind(row.get("kind")) and _human_namespace(row.get("namespace"))
        ]
        sections.append({
            "key": definition["key"],
            "title": definition["title"],
            "type": definition["type"],
            "description": definition["description"],
            "count": len(rows),
        })
        if include_items and (type_key is None or type_key == definition["key"]):
            items.extend(_sanitize_record(row, definition) for row in rows)
    return definitions, sections, items


def _matches(item, tokens):
    if not tokens:
        return True
    parts = []
    for key in ("title", "description", "summary", "doc_type_label", "bank", "year", "notes", "sectionTitle"):
        value = item.get(key)
        if value is not None:
            _all_text(value, parts)
    _all_text(item.get("fields"), parts)
    for attachment in item.get("attachments") or []:
        _all_text(attachment.get("title"), parts)
    blob = " ".join(parts).casefold().replace("ё", "е")
    digits = "".join(character for character in blob if character.isdigit())
    for token in tokens:
        normalized = token.casefold().replace("ё", "е")
        if normalized.isdigit() and len(normalized) >= 4:
            if normalized not in digits:
                return False
        elif normalized not in blob:
            return False
    return True


def _sorted_items(items, definitions):
    order = {d["key"]: index for index, d in enumerate(definitions)}
    def key(item):
        year = item.get("year")
        return (
            order.get(item.get("type"), 999),
            -(year if type(year) is int else 0) if item.get("layout") == "bank" else 0,
            str(item.get("title") or "").casefold(),
        )
    return sorted(items, key=key)


@router.get("/v3/ui/catalog")
def catalog(user=Depends(principal)):
    with transaction(user) as conn:
        _, sections, _ = _load_library(conn, user["actor"], include_items=False)
    return {"sections": sections}


@router.get("/v3/ui/records")
def library_records(type: str | None = None, q: str | None = Query(default=None, max_length=512),
                    user=Depends(principal)):
    with transaction(user) as conn:
        definitions, sections, items = _load_library(conn, user["actor"], type)
    tokens = [token for token in (q or "").casefold().replace("ё", "е").split() if token]
    items = [item for item in items if _matches(item, tokens)]
    return {"sections": sections, "items": _sorted_items(items, definitions)}


@router.get("/v3/ui/record/{ref:path}")
def library_record(ref: str, user=Depends(principal)):
    with transaction(user) as conn:
        definitions = _definitions(conn, user["actor"])
        record = core.read(conn, user["actor"], ref)
        if not record or record.get("deleted"):
            raise HTTPException(404, "not_found")
        match = None
        if not _human_kind(record.get("kind")) or not _human_namespace(record.get("namespace")):
            raise HTTPException(404, "not_found")
        for definition in definitions:
            if definition["storage_kind"] != record.get("kind"):
                continue
            if definition["namespace"] != record.get("namespace"):
                continue
            match = definition
            break
        if match is None:
            raise HTTPException(404, "not_found")
        item = _sanitize_record(record, match)
    return {"item": item}
