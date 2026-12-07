"""Minimal read-only client for the Atlas Administration API.

Authenticates with an Atlas service account (OAuth 2.0 client credentials).
The service account has the Project Read Only role, so this client cannot change
anything even if a caller asked it to.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

import httpx

BASE_URL = "https://cloud.mongodb.com"
TOKEN_URL = f"{BASE_URL}/api/oauth/token"
API_URL = f"{BASE_URL}/api/atlas/v2"

# Atlas versions its resources by date; each endpoint accepts specific versions.
V_FLEX = "2024-11-13"
V_DEFAULT = "2023-01-01"

logger = logging.getLogger(__name__)
_token_lock = threading.Lock()
_token: dict[str, Any] = {"value": "", "expires_at": 0.0}


class AtlasApiError(RuntimeError):
    """Raised with a short, secret-free message the agent can relay."""


def project_id() -> str:
    pid = os.environ.get("ATLAS_PROJECT_ID", "")
    if not pid:
        raise AtlasApiError("ATLAS_PROJECT_ID is not configured")
    return pid


def _access_token() -> str:
    with _token_lock:
        if _token["value"] and time.time() < _token["expires_at"] - 60:
            return _token["value"]
        client_id = os.environ.get("ATLAS_CLIENT_ID", "")
        client_secret = os.environ.get("ATLAS_CLIENT_SECRET", "")
        if not client_id or not client_secret:
            raise AtlasApiError("Atlas service account credentials are not configured")
        resp = httpx.post(
            TOKEN_URL,
            data={"grant_type": "client_credentials"},
            auth=(client_id, client_secret),
            timeout=20,
        )
        if resp.status_code != 200:
            raise AtlasApiError(f"Atlas token request failed with HTTP {resp.status_code}")
        body = resp.json()
        _token["value"] = body["access_token"]
        _token["expires_at"] = time.time() + float(body.get("expires_in", 3600))
        return _token["value"]


def get(path: str, version: str = V_DEFAULT, params: dict | None = None) -> dict:
    """GET an Admin API resource relative to /api/atlas/v2."""
    resp = httpx.get(
        f"{API_URL}/{path.lstrip('/')}",
        headers={
            "Authorization": f"Bearer {_access_token()}",
            "Accept": f"application/vnd.atlas.{version}+json",
        },
        params=params,
        timeout=30,
    )
    if resp.status_code >= 400:
        try:
            err = resp.json()
            # detail names the rejected IP for access-list errors; it never contains credentials.
            detail = " ".join(x for x in (err.get("errorCode"), err.get("detail")) if x)
        except ValueError:
            detail = ""
        logger.warning("Atlas API %s returned HTTP %s %s", path, resp.status_code, detail)
        raise AtlasApiError(f"Atlas API {path} returned HTTP {resp.status_code} {detail}".strip())
    return resp.json()
