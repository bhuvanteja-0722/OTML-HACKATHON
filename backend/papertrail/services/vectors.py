from __future__ import annotations

from functools import lru_cache
from typing import Any

from langchain_huggingface import HuggingFaceEmbeddings
from qdrant_client import QdrantClient, models

from ..config import settings


@lru_cache(maxsize=1)
def embeddings() -> HuggingFaceEmbeddings:
    return HuggingFaceEmbeddings(
        model_name=settings.embedding_model,
        # CPU avoids backend-specific native JIT crashes observed on some Apple ARM setups.
        model_kwargs={"device": "cpu"},
        encode_kwargs={"normalize_embeddings": True},
    )


@lru_cache(maxsize=1)
def qdrant_client() -> QdrantClient:
    return QdrantClient(path=str(settings.qdrant_path))


def ensure_vector_collection(name: str | None = None) -> None:
    collection = name or settings.qdrant_collection
    client = qdrant_client()
    if client.collection_exists(collection):
        # Keyword filters on Qdrant Cloud/Server require an explicit text payload index.
        if collection == settings.qdrant_collection:
            client.create_payload_index(
                collection_name=collection,
                field_name="text",
                field_schema=models.TextIndexParams(
                    type=models.TextIndexType.TEXT,
                    tokenizer=models.TokenizerType.WORD,
                    min_token_len=2,
                    max_token_len=40,
                    lowercase=True,
                ),
                wait=True,
            )
        return
    size = len(embeddings().embed_query("PaperTrail index setup"))
    client.create_collection(
        collection_name=collection,
        vectors_config=models.VectorParams(size=size, distance=models.Distance.COSINE),
    )
    if collection == settings.qdrant_collection:
        client.create_payload_index(
            collection_name=collection,
            field_name="text",
            field_schema=models.TextIndexParams(
                type=models.TextIndexType.TEXT,
                tokenizer=models.TokenizerType.WORD,
                min_token_len=2,
                max_token_len=40,
                lowercase=True,
            ),
            wait=True,
        )


def ensure_payload_collection(name: str) -> None:
    client = qdrant_client()
    if not client.collection_exists(name):
        # Paper and run records use Qdrant payloads only; their collections need no vectors.
        client.create_collection(collection_name=name, vectors_config={})


def upsert_chunks(records: list[dict[str, Any]]) -> None:
    if not records:
        return
    ensure_vector_collection()
    client = qdrant_client()
    # Legacy PaperTrail already has vectors for indexed chunks. Refresh their flat
    # payload schema without recalculating embeddings during the SQLite migration.
    existing = client.retrieve(
        collection_name=settings.qdrant_collection,
        ids=[record["chunk_id"] for record in records],
        with_payload=False,
        with_vectors=False,
    )
    existing_ids = {str(point.id) for point in existing}
    for record in records:
        if record["chunk_id"] in existing_ids:
            client.set_payload(
                collection_name=settings.qdrant_collection,
                payload={**record, "record_type": "chunk"},
                points=[record["chunk_id"]],
                wait=True,
            )
    missing = [record for record in records if record["chunk_id"] not in existing_ids]
    if not missing:
        return
    vectors = embeddings().embed_documents([str(record["text"]) for record in missing])
    points = []
    for record, vector in zip(missing, vectors):
        payload = {**record, "record_type": "chunk"}
        points.append(models.PointStruct(id=record["chunk_id"], vector=vector, payload=payload))
    client.upsert(collection_name=settings.qdrant_collection, points=points, wait=True)


def dense_search(query: str, limit: int, paper_id: str | None = None) -> list[dict[str, Any]]:
    ensure_vector_collection()
    must = [models.FieldCondition(key="record_type", match=models.MatchValue(value="chunk"))]
    if paper_id:
        must.append(models.FieldCondition(key="paper_id", match=models.MatchValue(value=paper_id)))
    response = qdrant_client().query_points(
        collection_name=settings.qdrant_collection,
        query=embeddings().embed_query(query),
        query_filter=models.Filter(must=must),
        limit=limit,
        with_payload=True,
    )
    rows = []
    for point in response.points:
        payload = dict(point.payload or {})
        rows.append({**payload, "dense_score": float(point.score), "text": payload.get("text", "")})
    return rows
