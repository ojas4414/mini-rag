import hashlib
import time
import uuid
from functools import lru_cache

import cohere
from pinecone import Pinecone, ServerlessSpec

from app.config import (
    DIMENSIONS,
    EMBED_MODEL,
    INDEX_NAME,
    RERANK_MODEL,
    UPSERT_BATCH,
    VISIBLE_POLL,
    VISIBLE_TIMEOUT,
    require,
)
from app.errors import AppError, provider_call


@lru_cache
def cohere_client():
    return cohere.ClientV2(api_key=require("COHERE_API_KEY"), max_retries=1)


@lru_cache
def get_index():
    key = require("PINECONE_API_KEY")
    with provider_call("Pinecone"):
        pc = Pinecone(api_key=key)
        if not pc.has_index(INDEX_NAME):
            pc.create_index(
                name=INDEX_NAME,
                dimension=DIMENSIONS,
                metric="cosine",
                spec=ServerlessSpec(cloud="aws", region="us-east-1"),
            )
        return pc.Index(INDEX_NAME)


def embed(texts, input_type):
    client = cohere_client()
    with provider_call("Cohere"):
        response = client.embed(
            model=EMBED_MODEL,
            texts=texts,
            input_type=input_type,
            output_dimension=DIMENSIONS,
            embedding_types=["float"],
        )
    return response.embeddings.float_, input_tokens(response)


def rerank(question, documents, top_n):
    client = cohere_client()
    with provider_call("Cohere"):
        response = client.rerank(model=RERANK_MODEL, query=question, documents=documents, top_n=top_n)
    return [(r.index, r.relevance_score) for r in response.results], input_tokens(response)


def input_tokens(response):
    for usage in (response.meta and response.meta.billed_units, response.meta and response.meta.tokens):
        if usage and usage.input_tokens:
            return int(usage.input_tokens)
    return 0


def find_similar(session_id, vector, count):
    index = get_index()
    with provider_call("Pinecone"):
        matches = index.query(
            vector=vector,
            top_k=count,
            filter={"session_id": {"$eq": session_id}},
            include_values=True,
            include_metadata=True,
        ).matches
    return [{**m.metadata, "position": int(m.metadata["position"])} for m in matches], [m.values for m in matches]


def count_vectors():
    index = get_index()
    with provider_call("Pinecone"):
        return index.describe_index_stats().total_vector_count


def find_ids(session_id, title, doc_hash_rule):
    index = get_index()
    ids, token = [], None
    while True:
        page = index.fetch_by_metadata(
            filter={
                "session_id": {"$eq": session_id},
                "title": {"$eq": title},
                "doc_hash": doc_hash_rule,
            },
            limit=100,
            pagination_token=token,
        )
        ids += page.vectors
        token = page.pagination and page.pagination.next
        if not token:
            return ids


def wait_until_visible(ids, session_id, title, doc_hash):
    deadline = time.monotonic() + VISIBLE_TIMEOUT
    while not set(ids) <= set(find_ids(session_id, title, {"$eq": doc_hash})):
        if time.monotonic() > deadline:
            raise AppError(503, "The new text was sent but is not searchable yet. Add it again to finish.")
        time.sleep(VISIBLE_POLL)


def store_document(session_id, source, title, text, chunks):
    index = get_index()
    doc_hash = hashlib.sha256(text.encode()).hexdigest()
    ids = [str(uuid.uuid5(uuid.NAMESPACE_OID, f"{session_id}:{doc_hash}:{c['position']}")) for c in chunks]
    with provider_call("Pinecone"):
        stored = index.fetch(ids=ids).vectors
        stale = find_ids(session_id, title, {"$ne": doc_hash}) if title else []

    if not title:
        title = stored[ids[0]].metadata["title"] if ids[0] in stored else f"Pasted text {doc_hash[:8]}"

    vectors = {
        id: stored[id].values
        for id, c in zip(ids, chunks)
        if id in stored and stored[id].metadata["text"] == c["text"]
    }
    missing = [(id, c["text"]) for id, c in zip(ids, chunks) if id not in vectors]
    if missing:
        vectors.update(zip([id for id, _ in missing], embed([t for _, t in missing], "search_document")[0], strict=True))

    records = [
        {
            "id": id,
            "values": vectors[id],
            "metadata": {**c, "session_id": session_id, "source": source, "title": title, "doc_hash": doc_hash},
        }
        for id, c in zip(ids, chunks)
    ]
    with provider_call("Pinecone"):
        for i in range(0, len(records), UPSERT_BATCH):
            index.upsert(vectors=records[i:i + UPSERT_BATCH])

        # Pinecone writes can lag. Waiting keeps old chunks until the new ones are searchable,
        # and lets the next upload see these chunks when it looks for old versions.
        wait_until_visible(ids, session_id, title, doc_hash)
        for i in range(0, len(stale), 1000):
            index.delete(ids=stale[i:i + 1000])

    return {"title": title, "chunks": len(chunks), "embedded": len(missing), "replaced": len(stale)}
