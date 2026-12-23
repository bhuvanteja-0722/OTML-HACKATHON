from functools import lru_cache

from langchain_huggingface import HuggingFaceEmbeddings
from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient, models

from ..config import settings


@lru_cache(maxsize=1)
def embeddings() -> HuggingFaceEmbeddings:
    return HuggingFaceEmbeddings(
        model_name=settings.embedding_model,
        encode_kwargs={"normalize_embeddings": True},
    )


@lru_cache(maxsize=1)
def vector_store() -> QdrantVectorStore:
    client = QdrantClient(path=str(settings.qdrant_path))
    if not client.collection_exists(settings.qdrant_collection):
        size = len(embeddings().embed_query("PaperTrail index setup"))
        client.create_collection(settings.qdrant_collection, vectors_config={
            "dense": models.VectorParams(size=size, distance=models.Distance.COSINE)
        })
    return QdrantVectorStore(client=client, collection_name=settings.qdrant_collection, embedding=embeddings(), vector_name="dense")
