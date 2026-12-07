"""Database sizes read with listDatabases, for clusters where Atlas has no metrics API.

Uses atlas-health's own database user (MONGODB_URI). listDatabases returns names and
sizes only, never documents.
"""

from __future__ import annotations

import os
import urllib.parse

from pymongo import MongoClient

FLEX_STORAGE_LIMIT_BYTES = 5 * 1024**3


class StorageError(RuntimeError):
    """Raised with a short, secret-free message the agent can relay."""


def _client_for(cluster: dict) -> MongoClient:
    uri = os.environ.get("MONGODB_URI", "")
    if not uri:
        raise StorageError("MONGODB_URI is not configured")
    expected = (cluster.get("connection_host") or "").removeprefix("mongodb+srv://")
    if expected and urllib.parse.urlsplit(uri).hostname != expected:
        raise StorageError(f"No database credentials for cluster '{cluster.get('name')}'")
    return MongoClient(uri, serverSelectionTimeoutMS=10000, appname="atlas-health")


def storage_usage(cluster: dict) -> dict:
    try:
        with _client_for(cluster) as client:
            dbs = client.admin.command("listDatabases")["databases"]
    except StorageError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise StorageError(f"listDatabases failed: {type(exc).__name__}") from exc
    sizes = {d["name"]: d.get("sizeOnDisk", 0) for d in dbs if d["name"] not in ("admin", "local")}
    total = sum(sizes.values())
    out: dict = {
        "cluster": cluster.get("name"),
        "type": cluster.get("type"),
        "databases_bytes": sizes,
        "total_bytes": total,
        "total_mb": round(total / 1024**2, 1),
    }
    if cluster.get("type") == "FLEX":
        out["limit_bytes"] = FLEX_STORAGE_LIMIT_BYTES
        out["used_percent"] = round(100 * total / FLEX_STORAGE_LIMIT_BYTES, 2)
    return out
