"""Typed logical tables. All durable data goes through the version log."""

from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ws import core
from ws.auth import principal
from ws.db import transaction

router = APIRouter(prefix="/v3/tables")
Name = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00]+$")]
Identifier = Annotated[str, Field(min_length=1, max_length=512, pattern=r"^[^\x00]+$")]
Scalar = str | int | float | bool | None


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Column(Input):
    name: Name
    type: Literal["text", "integer", "number", "boolean", "date", "datetime", "ref"]
    required: bool = False
    unit: Name | None = None
    choices: list[str] | None = Field(default=None, min_length=1, max_length=1000)
    ref_kind: Name | None = None

    @model_validator(mode="after")
    def check_options(self):
        if self.unit and self.type not in ("integer", "number"):
            raise ValueError("unit requires a numeric column")
        if self.choices and self.type != "text":
            raise ValueError("choices require a text column")
        if self.ref_kind and self.type != "ref":
            raise ValueError("ref_kind requires a reference")
        return self

    def normalize(self, value):
        if value is None and not self.required:
            return None
        if self.type == "integer" and type(value) is int:
            return value
        if self.type == "number" and type(value) in (int, float):
            return value
        if self.type == "boolean" and type(value) is bool:
            return value
        if isinstance(value, str) and "\x00" not in value:
            if self.type == "text" and (not self.choices or value in self.choices):
                return value
            if self.type == "ref" and value.strip() and len(value.encode()) <= 512:
                return value
            try:
                if (
                    self.type == "date"
                    and date.fromisoformat(value).isoformat() == value
                ):
                    return value
                if self.type == "datetime":
                    dt = datetime.fromisoformat(value)
                    if dt.tzinfo:
                        return dt.astimezone(UTC).isoformat(timespec="microseconds")
            except (ValueError, OverflowError):
                pass
        raise HTTPException(422, f"invalid {self.type} in {self.name}")


class Table(Input):
    id: Identifier
    namespace: Name
    title: str
    expected: Literal[0] = 0
    columns: list[Column] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def distinct_names(self):
        if len({c.name for c in self.columns}) != len(self.columns):
            raise ValueError("duplicate columns")
        if sum(c.type == "ref" for c in self.columns) > 1:
            raise ValueError(
                "one reference per row; use link records for additional references"
            )
        return self


class Child(Input):
    id: Identifier
    expected: int = Field(default=0, ge=0, le=2**63 - 1)
    title: str | None = None


class Row(Child):
    values: dict[str, Scalar]


class Filter(Input):
    column: Name
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "contains", "is_null"]
    value: Scalar = None


class Sort(Input):
    column: Name
    desc: bool = False


class Aggregate(Input):
    op: Literal["count", "sum", "avg", "min", "max"]
    column: Name | None = None
    alias: Name


class Query(Input):
    filters: list[Filter] = Field(default_factory=list, max_length=64)
    sort: list[Sort] = Field(default_factory=list, max_length=32)
    group_by: list[Name] = Field(default_factory=list, max_length=32)
    aggregates: list[Aggregate] = Field(default_factory=list, max_length=32)
    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0, le=10_000_000)


class RequestQuery(Query):
    view_id: Identifier | None = None


class View(Child):
    query: Query


def validate_commit(conn, actor, ops):
    """Guard the public generic commit endpoint. Deletes retain normal CAS semantics."""
    for op in ops:
        if (
            isinstance(op, dict)
            and op.get("op") != "delete"
            and op.get("kind") in ("ws.row", "ws.view", "ws.table")
        ):
            raise HTTPException(422, "use the tables API for typed records")


def _live(conn, actor, rid, kind):
    record = core.read(conn, actor, rid)
    if not record or record["deleted"] or record["kind"] != kind:
        raise HTTPException(404, "record unavailable")
    return record


def _writable(ns):
    if ns in ("journal", "legacy"):
        raise HTTPException(403, "reserved namespace")


def _columns(table):
    return {c["name"]: Column.model_validate(c) for c in table["data"]["columns"]}


@router.post("")
def create_table(req: Table, user: Annotated[dict, Depends(principal)]):
    _writable(req.namespace)
    if "/" in req.id:
        raise HTTPException(422, "table id must be a single path segment")
    with transaction(user) as conn:
        return core.commit(
            conn,
            user["actor"],
            [
                {
                    "id": req.id,
                    "namespace": req.namespace,
                    "expected": 0,
                    "title": req.title,
                    "kind": "ws.table",
                    "data": {"columns": [c.model_dump() for c in req.columns]},
                }
            ],
        )


@router.get("/{table_id}")
def get_table(table_id: str, user: Annotated[dict, Depends(principal)]):
    with transaction(user) as conn:
        return _live(conn, user["actor"], table_id, "ws.table")


def _belongs(record, table):
    data = record["data"]
    if (
        record["namespace"] != table["namespace"]
        or data["table_id"] != table["id"]
        or data["table_version"] != table["version"]
    ):
        raise HTTPException(409, "different table")


def _save(table_id, req, user):
    actor = user["actor"]
    kind = "ws.row" if isinstance(req, Row) else "ws.view"
    with transaction(user) as conn:
        # Serialize reference/schema validation with core commits, including deletes.
        conn.execute("SELECT seq FROM ws_clock FOR UPDATE")
        table = _live(conn, actor, table_id, "ws.table")
        ns = table["namespace"]
        _writable(ns)
        if req.expected:
            _belongs(_live(conn, actor, req.id, kind), table)
        columns = _columns(table)
        data = {"table_id": table_id, "table_version": table["version"]}
        target_id = None
        if isinstance(req, Row):
            if req.values.keys() - columns.keys():
                raise HTTPException(422, "unknown column")
            values = {}
            for name, col in columns.items():
                value = col.normalize(req.values.get(name))
                if col.type == "ref" and value is not None:
                    target_id = value
                    target = core.read(conn, actor, value)
                    if (
                        not target
                        or target["deleted"]
                        or target["namespace"] != ns
                        or (col.ref_kind and target["kind"] != col.ref_kind)
                    ):
                        raise HTTPException(422, f"invalid reference in {name}")
                values[name] = value
            data["values"] = values
        else:
            _compile(table, req.query)
            data["query"] = req.query.model_dump()
        return core.commit(
            conn,
            actor,
            [
                {
                    "id": req.id,
                    "namespace": ns,
                    "expected": req.expected,
                    "title": req.title,
                    "kind": kind,
                    "source_id": table_id,
                    "data": data,
                    "target_id": target_id,
                }
            ],
        )


@router.post("/{table_id}/rows")
def save_row(table_id: str, req: Row, user: Annotated[dict, Depends(principal)]):
    return _save(table_id, req, user)


@router.post("/{table_id}/views")
def save_view(table_id: str, req: View, user: Annotated[dict, Depends(principal)]):
    return _save(table_id, req, user)


def _compile(table, req):
    """Build SQL only from fixed operators and generated positions, bind all names."""
    columns = _columns(table)
    args = {
        "ns": table["namespace"],
        "tid": table["id"],
        "rev": str(table["version"]),
        "limit": req.limit,
        "offset": req.offset,
    }

    def cell(name):
        if name not in columns:
            raise HTTPException(422, "unknown column")
        key = f"col{len(args)}"
        args[key] = name
        return f"nullif(data->'values'->%({key})s::text,'null'::jsonb)"

    predicates = [
        "kind='ws.row'",
        "NOT deleted",
        "namespace=%(ns)s",
        "source_id=%(tid)s",
        "ws_can_read(namespace)",
        "ws_can_id(id)",
        "ws_can_reference(source_id)",
        "ws_can_reference(target_id)",
        "md5(data->>'table_id')=md5(%(tid)s)",
        "data->>'table_id'=%(tid)s",
        "data->>'table_version'=%(rev)s",
    ]
    operators = {"eq": "=", "ne": "<>", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}
    for i, f in enumerate(req.filters):
        expression = cell(f.column)
        col = columns[f.column]
        if f.op == "is_null":
            if f.value is not None and type(f.value) is not bool:
                raise HTTPException(422, "is_null expects a boolean")
            predicates.append(
                expression + (" IS NOT NULL" if f.value is False else " IS NULL")
            )
        elif f.value is None:
            raise HTTPException(422, "use is_null")
        elif f.op == "contains":
            if col.type != "text" or not isinstance(f.value, str) or "\x00" in f.value:
                raise HTTPException(422, "contains expects text")
            args[f"v{i}"] = f.value
            predicates.append(
                f"strpos(lower(ws_search_fold({expression} #>> '{{}}')),lower(ws_search_fold(%(v{i})s)))>0"
            )
        else:
            args[f"v{i}"] = Jsonb(col.normalize(f.value))
            predicates.append(f"{expression} {operators[f.op]} %(v{i})s")

    names = req.group_by + [a.alias for a in req.aggregates]
    if len(names) != len(set(names)):
        raise HTTPException(422, "duplicate output name")
    projections = [cell(name) for name in req.group_by]
    for agg in req.aggregates:
        arg = cell(agg.column) if agg.column else "*"
        if agg.op != "count":
            if not agg.column or columns[agg.column].type not in ("number", "integer"):
                raise HTTPException(422, "numeric column required")
            arg += "::numeric"
        projections.append(f"{agg.op}({arg})")
    group = ""
    if req.group_by:
        group = "GROUP BY " + ",".join(str(i + 1) for i in range(len(req.group_by)))
    order = []
    for sort in req.sort:
        if names and sort.column not in names:
            raise HTTPException(422, "sort by an output column")
        expression = str(names.index(sort.column) + 1) if names else cell(sort.column)
        order.append(expression + (" DESC" if sort.desc else " ASC") + " NULLS LAST")
    if not names:
        order.append("id")
    else:
        order.extend(str(i + 1) for i in range(len(req.group_by)))
    sorting = "ORDER BY " + ",".join(order) if order else ""
    select = ",".join(f"{p} AS x{i}" for i, p in enumerate(projections))
    select = select or "id,version,seq,title,data->'values' AS values"
    sql = f"""SELECT {select} FROM ws_records WHERE {" AND ".join(predicates)}
              {group} {sorting} LIMIT %(limit)s OFFSET %(offset)s"""
    return sql, args, names


@router.post("/{table_id}/query")
def query_table(
    table_id: str, req: RequestQuery, user: Annotated[dict, Depends(principal)]
):
    with transaction(user) as conn:
        actor = user["actor"]
        table = _live(conn, actor, table_id, "ws.table")
        if req.view_id:
            view = _live(conn, actor, req.view_id, "ws.view")
            _belongs(view, table)
            override = req.model_dump(exclude_unset=True, exclude={"view_id"})
            if override.keys() - {"limit", "offset"}:
                raise HTTPException(422, "only pagination can override a view")
            req = Query.model_validate({**view["data"]["query"], **override})
        sql, args, names = _compile(table, req)
        rows = conn.execute(sql, args).fetchall()
        if names:
            rows = [
                {name: row[f"x{i}"] for i, name in enumerate(names)} for row in rows
            ]
        return {"items": rows}
