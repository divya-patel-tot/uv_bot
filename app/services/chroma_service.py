"""ChromaDB access, one persistent collection per bot.

One collection per bot (not one global collection filtered by metadata) so
tenant isolation is structural: deleting a bot deletes its collection
outright, and there's no risk of a forgotten `where={"bot_id": ...}` filter
leaking another tenant's chunks into a retrieval call.
"""

from functools import lru_cache

import chromadb
from chromadb.config import Settings as ChromaSettings
from sentence_transformers import SentenceTransformer

from app.config import get_settings

settings = get_settings()


@lru_cache
def get_chroma_client() -> chromadb.ClientAPI:
    return chromadb.PersistentClient(
        path=settings.CHROMA_PERSIST_DIR,
        settings=ChromaSettings(anonymized_telemetry=False),
    )


@lru_cache
def get_embedding_model() -> SentenceTransformer:
    return SentenceTransformer(settings.EMBEDDING_MODEL_NAME)


def _collection_name(bot_id: str) -> str:
    return f"bot_{bot_id}".replace("-", "_")


def get_or_create_collection(bot_id: str):
    return get_chroma_client().get_or_create_collection(name=_collection_name(bot_id))


def embed_texts(texts: list[str]) -> list[list[float]]:
    model = get_embedding_model()
    return model.encode(texts, convert_to_numpy=True).tolist()


def upsert_chunks(bot_id: str, document_id: str, chunks: list[str]) -> int:
    if not chunks:
        return 0
    collection = get_or_create_collection(bot_id)
    embeddings = embed_texts(chunks)
    ids = [f"{document_id}_{i}" for i in range(len(chunks))]
    metadatas = [{"bot_id": bot_id, "document_id": document_id, "chunk_index": i} for i in range(len(chunks))]
    collection.upsert(ids=ids, embeddings=embeddings, documents=chunks, metadatas=metadatas)
    return len(chunks)


def delete_document_chunks(bot_id: str, document_id: str) -> None:
    collection = get_or_create_collection(bot_id)
    collection.delete(where={"document_id": document_id})


def delete_bot_collection(bot_id: str) -> None:
    try:
        get_chroma_client().delete_collection(name=_collection_name(bot_id))
    except Exception:
        # Collection may never have been created (bot had no KB docs) - fine.
        pass


def query_similar_chunks(bot_id: str, query_text: str, top_k: int = 4) -> list[dict]:
    collection = get_or_create_collection(bot_id)
    if collection.count() == 0:
        return []
    query_embedding = embed_texts([query_text])[0]
    results = collection.query(query_embeddings=[query_embedding], n_results=min(top_k, collection.count()))

    chunks: list[dict] = []
    documents = results.get("documents") or [[]]
    metadatas = results.get("metadatas") or [[]]
    distances = results.get("distances") or [[]]
    for text, meta, distance in zip(documents[0], metadatas[0], distances[0]):
        chunks.append(
            {
                "document_id": meta.get("document_id"),
                "chunk_index": meta.get("chunk_index"),
                "text": text,
                "score": 1 - distance if distance is not None else None,
            }
        )
    return chunks
