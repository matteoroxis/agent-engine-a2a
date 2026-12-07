"""MongoDB-backed runbook store: Voyage embeddings + Atlas hybrid (vector + full-text) search."""

from __future__ import annotations

import logging
import os
import time
from functools import lru_cache
from typing import Any

import httpx
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.operations import SearchIndexModel

logger = logging.getLogger(__name__)

DB_NAME = os.environ.get("RUNBOOKS_DB", "ops_assistant")
RUNBOOKS = "runbooks"
CHUNKS = "runbook_chunks"
VECTOR_INDEX = "runbook_chunks_vector"
TEXT_INDEX = "runbook_chunks_text"

# Voyage keys created directly at voyageai.com use api.voyageai.com; keys provisioned through
# Atlas (e.g. by `agentengine atlas setup`) use ai.mongodb.com. VOYAGE_API_URL pins one;
# otherwise both are tried and the first that accepts the key is remembered.
VOYAGE_URLS = [
    os.environ["VOYAGE_API_URL"]
] if os.environ.get("VOYAGE_API_URL") else [
    "https://api.voyageai.com/v1/embeddings",
    "https://ai.mongodb.com/v1/embeddings",
]
EMBED_MODEL = os.environ.get("RUNBOOK_EMBED_MODEL", "voyage-4-large")
EMBED_DIM = int(os.environ.get("RUNBOOK_EMBED_DIM", "1024"))
EMBED_BATCH = 64
EMBED_MAX_RETRIES = 5

RRF_K = 60  # Reciprocal Rank Fusion constant.


@lru_cache(maxsize=1)
def get_db() -> Database:
    uri = os.environ.get("MONGODB_URI", "")
    if not uri:
        raise RuntimeError("MONGODB_URI is not set")
    return MongoClient(uri, appname="ops-runbook-assistant")[DB_NAME]


def _post_with_retries(client: httpx.Client, api_key: str, payload: dict) -> httpx.Response:
    """POST to the Voyage endpoint that accepts the key, retrying 429/5xx with backoff."""
    resp: httpx.Response | None = None
    for url in list(VOYAGE_URLS):
        for attempt in range(EMBED_MAX_RETRIES + 1):
            resp = client.post(url, headers={"Authorization": f"Bearer {api_key}"}, json=payload)
            retryable = resp.status_code == 429 or resp.status_code >= 500
            if not retryable or attempt == EMBED_MAX_RETRIES:
                break
            retry_after = resp.headers.get("retry-after", "")
            delay = float(retry_after) if retry_after.isdigit() else min(2**attempt * 2, 30)
            logger.warning("Voyage returned %s; retrying in %.0fs", resp.status_code, delay)
            time.sleep(delay)
        if resp.status_code in (401, 403) and url != VOYAGE_URLS[-1]:
            logger.info("Voyage key rejected by %s; trying next endpoint", url)
            continue
        if resp.status_code < 400 and VOYAGE_URLS[0] != url:
            VOYAGE_URLS.remove(url)
            VOYAGE_URLS.insert(0, url)  # remember the working endpoint for this process
        break
    assert resp is not None
    return resp


def embed(texts: list[str], input_type: str) -> list[list[float]]:
    """Embed texts with Voyage. input_type is 'document' for ingestion, 'query' for search."""
    api_key = os.environ.get("VOYAGE_API_KEY", "")
    if not api_key:
        raise RuntimeError("VOYAGE_API_KEY is not set")
    vectors: list[list[float]] = []
    with httpx.Client(timeout=60) as client:
        for start in range(0, len(texts), EMBED_BATCH):
            batch = texts[start : start + EMBED_BATCH]
            payload = {
                "input": batch,
                "model": EMBED_MODEL,
                "input_type": input_type,
                "output_dimension": EMBED_DIM,
            }
            resp = _post_with_retries(client, api_key, payload)
            resp.raise_for_status()
            data = sorted(resp.json()["data"], key=lambda d: d["index"])
            vectors.extend(d["embedding"] for d in data)
    return vectors


# --- Search indexes ---------------------------------------------------------

VECTOR_INDEX_DEFINITION = {
    "fields": [
        {"type": "vector", "path": "embedding", "numDimensions": EMBED_DIM, "similarity": "cosine"},
        {"type": "filter", "path": "service"},
        {"type": "filter", "path": "runbook_id"},
    ]
}

TEXT_INDEX_DEFINITION = {
    "mappings": {
        "dynamic": False,
        "fields": {
            "title": {"type": "string"},
            "section": {"type": "string"},
            "content": {"type": "string"},
            "tags": {"type": "string"},
            "service": {"type": "token"},
        },
    }
}


def ensure_indexes(db: Database, wait_seconds: int = 180) -> None:
    """Create the regular and search indexes if missing, then wait until they are queryable."""
    if CHUNKS not in db.list_collection_names():
        db.create_collection(CHUNKS)
    chunks = db[CHUNKS]
    chunks.create_index([("runbook_id", 1), ("chunk_index", 1)], unique=True)
    db[RUNBOOKS].create_index("runbook_id", unique=True)

    existing = {idx["name"] for idx in chunks.list_search_indexes()}
    if VECTOR_INDEX not in existing:
        logger.info("Creating vector search index %s", VECTOR_INDEX)
        chunks.create_search_index(
            SearchIndexModel(definition=VECTOR_INDEX_DEFINITION, name=VECTOR_INDEX, type="vectorSearch")
        )
    if TEXT_INDEX not in existing:
        logger.info("Creating full-text search index %s", TEXT_INDEX)
        chunks.create_search_index(
            SearchIndexModel(definition=TEXT_INDEX_DEFINITION, name=TEXT_INDEX, type="search")
        )

    if wait_seconds <= 0:
        return
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        states = {idx["name"]: idx.get("queryable", False) for idx in chunks.list_search_indexes()}
        if states.get(VECTOR_INDEX) and states.get(TEXT_INDEX):
            return
        time.sleep(3)
    logger.warning("Search indexes not queryable after %ss; they may still be building", wait_seconds)


# --- Retrieval --------------------------------------------------------------

_RESULT_FIELDS = {
    "_id": 0,
    "chunk_id": {"$concat": ["$runbook_id", "#", {"$toString": "$chunk_index"}]},
    "runbook_id": 1,
    "title": 1,
    "section": 1,
    "service": 1,
    "severity": 1,
    "source_path": 1,
    "content": 1,
}


def _vector_hits(db: Database, query_vector: list[float], service: str, limit: int) -> list[dict]:
    stage: dict[str, Any] = {
        "index": VECTOR_INDEX,
        "path": "embedding",
        "queryVector": query_vector,
        "numCandidates": max(100, limit * 20),
        "limit": limit,
    }
    if service:
        stage["filter"] = {"service": service}
    return list(db[CHUNKS].aggregate([{"$vectorSearch": stage}, {"$project": _RESULT_FIELDS}]))


def _text_hits(db: Database, query: str, service: str, limit: int) -> list[dict]:
    compound: dict[str, Any] = {
        "must": [{"text": {"query": query, "path": ["title", "section", "content", "tags"]}}]
    }
    if service:
        compound["filter"] = [{"equals": {"path": "service", "value": service}}]
    pipeline = [
        {"$search": {"index": TEXT_INDEX, "compound": compound}},
        {"$limit": limit},
        {"$project": _RESULT_FIELDS},
    ]
    return list(db[CHUNKS].aggregate(pipeline))


def search(query: str, service: str = "", top_k: int = 5) -> list[dict]:
    """Hybrid search: vector + full-text ranked lists fused with Reciprocal Rank Fusion."""
    db = get_db()
    service = service.strip().lower()
    candidates = top_k * 3
    ranked_lists = [_vector_hits(db, embed([query], "query")[0], service, candidates)]
    try:
        ranked_lists.append(_text_hits(db, query, service, candidates))
    except Exception:  # Text index missing or still building: degrade to vector-only.
        logger.warning("Full-text search failed; using vector results only", exc_info=True)

    fused: dict[str, dict] = {}
    for hits in ranked_lists:
        for rank, hit in enumerate(hits):
            entry = fused.setdefault(hit["chunk_id"], {**hit, "score": 0.0})
            entry["score"] += 1.0 / (RRF_K + rank + 1)
    results = sorted(fused.values(), key=lambda h: h["score"], reverse=True)[:top_k]
    for r in results:
        r["score"] = round(r["score"], 4)
    return results


def get_runbook(runbook_id: str) -> dict | None:
    return get_db()[RUNBOOKS].find_one(
        {"runbook_id": runbook_id}, {"_id": 0, "content_hash": 0, "ingested_at": 0}
    )


def list_runbooks(service: str = "") -> list[dict]:
    query = {"service": service.strip().lower()} if service.strip() else {}
    projection = {"_id": 0, "runbook_id": 1, "title": 1, "service": 1, "severity": 1, "tags": 1}
    return list(get_db()[RUNBOOKS].find(query, projection).sort("runbook_id", 1))
