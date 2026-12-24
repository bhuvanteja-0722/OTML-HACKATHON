from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from qdrant_client import models

from .config import settings
from .services.vectors import ensure_payload_collection, ensure_vector_collection, qdrant_client, upsert_chunks

RECORDS_COLLECTION = f"{settings.qdrant_collection}_records"
RUNS_COLLECTION = f"{settings.qdrant_collection}_runs"
MIGRATION_ID = str(uuid.uuid5(uuid.NAMESPACE_URL, "papertrail:sqlite-to-qdrant:v1"))


def _point_id(kind: str, value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"papertrail:{kind}:{value}"))


def _record_filter(record_type: str, paper_id: str | None = None) -> models.Filter:
    must = [models.FieldCondition(key="record_type", match=models.MatchValue(value=record_type))]
    if paper_id is not None:
        must.append(models.FieldCondition(key="paper_id", match=models.MatchValue(value=paper_id)))
    return models.Filter(must=must)


def _scroll_all(collection: str, scroll_filter: models.Filter | None = None, limit: int = 1000) -> list[Any]:
    rows: list[Any] = []
    offset = None
    while True:
        page, offset = qdrant_client().scroll(
            collection_name=collection,
            scroll_filter=scroll_filter,
            limit=limit,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        rows.extend(page)
        if offset is None or not page:
            return rows


def initialize() -> None:
    ensure_vector_collection()
    ensure_payload_collection(RECORDS_COLLECTION)
    ensure_payload_collection(RUNS_COLLECTION)
    _migrate_legacy_sqlite()


def upsert_paper(paper: dict[str, Any]) -> None:
    payload = {**paper, "record_type": "paper"}
    qdrant_client().upsert(
        collection_name=RECORDS_COLLECTION,
        points=[models.PointStruct(id=_point_id("paper", str(paper["id"])), vector={}, payload=payload)],
        wait=True,
    )


def get_paper(paper_id: str) -> dict[str, Any] | None:
    points = qdrant_client().retrieve(
        collection_name=RECORDS_COLLECTION,
        ids=[_point_id("paper", paper_id)],
        with_payload=True,
        with_vectors=False,
    )
    if not points or points[0].payload.get("record_type") != "paper":
        return None
    return dict(points[0].payload)


def list_papers() -> list[dict[str, Any]]:
    points = _scroll_all(RECORDS_COLLECTION, _record_filter("paper"))
    rows = [dict(point.payload or {}) for point in points]
    return sorted(rows, key=lambda row: row.get("added_at", ""), reverse=True)


def delete_paper_record(paper_id: str) -> bool:
    paper = get_paper(paper_id)
    if paper is None:
        return False
    qdrant_client().delete(
        collection_name=RECORDS_COLLECTION,
        points_selector=models.PointIdsList(points=[_point_id("paper", paper_id)]),
        wait=True,
    )
    return True


def delete_paper_chunks(paper_id: str) -> None:
    qdrant_client().delete(
        collection_name=settings.qdrant_collection,
        points_selector=models.FilterSelector(filter=_record_filter("chunk", paper_id)),
        wait=True,
    )


def chunks_for_paper(paper_id: str) -> list[dict[str, Any]]:
    points = _scroll_all(settings.qdrant_collection, _record_filter("chunk", paper_id))
    return [dict(point.payload or {}) for point in points]


def lexical_search(tokens: list[str], paper_id: str | None = None, limit: int = 10000) -> list[dict[str, Any]]:
    if not tokens:
        return []
    must = [models.FieldCondition(key="record_type", match=models.MatchValue(value="chunk"))]
    if paper_id is not None:
        must.append(models.FieldCondition(key="paper_id", match=models.MatchValue(value=paper_id)))
    should = [models.FieldCondition(key="text", match=models.MatchText(text=token)) for token in tokens]
    points = _scroll_all(settings.qdrant_collection, models.Filter(must=must, should=should), limit=limit)
    return [dict(point.payload or {}) for point in points]


def save_run(run: dict[str, Any]) -> None:
    payload = {
        "record_type": "run",
        "id": run["run_id"],
        "question": run["question"],
        "answer": run.get("answer", ""),
        "trace_json": json.dumps(run.get("trace", []), ensure_ascii=False),
        "sources_json": json.dumps(run.get("sources", []), ensure_ascii=False),
        "latency_ms": int(run.get("latency_ms", 0)),
        "tool_calls": int(run.get("tool_calls", 0)),
        "prompt_tokens": int(run.get("prompt_tokens", 0)),
        "output_tokens": int(run.get("output_tokens", 0)),
        "created_at": run["created_at"],
    }
    qdrant_client().upsert(
        collection_name=RUNS_COLLECTION,
        points=[models.PointStruct(id=_point_id("run", str(run["run_id"])), vector={}, payload=payload)],
        wait=True,
    )


def recent_runs(limit: int = 40) -> list[dict[str, Any]]:
    points = _scroll_all(RUNS_COLLECTION, _record_filter("run"))
    rows = [dict(point.payload or {}) for point in points]
    return sorted(rows, key=lambda row: row.get("created_at", ""), reverse=True)[:limit]


def _migrate_legacy_sqlite() -> None:
    """One-time, idempotent import of existing app data; SQLite is not used at runtime."""
    marker = qdrant_client().retrieve(
        collection_name=RECORDS_COLLECTION,
        ids=[MIGRATION_ID],
        with_payload=True,
        with_vectors=False,
    )
    if marker:
        return
    old_path = settings.sqlite_path
    if old_path.is_file():
        connection = sqlite3.connect(old_path)
        connection.row_factory = sqlite3.Row
        try:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "papers" in tables:
                papers = [dict(row) for row in connection.execute("SELECT * FROM papers")]
                chunks = [dict(row) for row in connection.execute("SELECT * FROM chunks")] if "chunks" in tables else []
                runs = [dict(row) for row in connection.execute("SELECT * FROM runs")] if "runs" in tables else []
            else:
                papers, chunks, runs = [], [], []
        finally:
            connection.close()
        for paper in papers:
            upsert_paper(paper)
        if chunks:
            chunk_records = []
            for chunk in chunks:
                owner = next((paper for paper in papers if paper["id"] == chunk["paper_id"]), {})
                chunk_records.append({
                    "chunk_id": _point_id("chunk", str(chunk["id"])),
                    "paper_id": chunk["paper_id"],
                    "paper_title": owner.get("title", "Untitled paper"),
                    "filename": owner.get("filename", ""),
                    "section": chunk.get("section", "Paper text"),
                    "page": chunk.get("page", 1),
                    "source_url": chunk.get("source_url", ""),
                    "text": chunk.get("body", ""),
                })
            upsert_chunks(chunk_records)
        for run in runs:
            save_run({
                "run_id": run["id"], "question": run["question"], "answer": run["answer"],
                "trace": json.loads(run.get("trace_json") or "[]"),
                "sources": json.loads(run.get("sources_json") or "[]"),
                "latency_ms": run["latency_ms"], "tool_calls": run["tool_calls"],
                "prompt_tokens": run.get("prompt_tokens", 0), "output_tokens": run.get("output_tokens", 0),
                "created_at": run["created_at"],
            })
    qdrant_client().upsert(
        collection_name=RECORDS_COLLECTION,
        points=[models.PointStruct(id=MIGRATION_ID, vector={}, payload={"record_type": "migration", "id": "sqlite-to-qdrant-v1"})],
        wait=True,
    )
