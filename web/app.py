"""Incident Desk console backend.

Serves the static chat UI and proxies chat requests to the Atlas Agent Engine invoke API.
Credentials and project/workspace IDs stay server-side; the browser only talks to /api/*.

Configuration (environment variables):
    AGENT_API_BASE        Agent Engine API base URL. Default: https://agentengine.mongodb.com
                          Local dev stack: http://ops-runbook-assistant-ui:3000
    AGENT_PROJECT_ID      Agent Engine project ID (required)
    AGENT_WORKSPACE_ID    Agent Engine workspace ID (required)
    AGENT_CLIENT_ID       Service account client ID (ae_sa_id_...). Omit for the local stack.
    AGENT_CLIENT_SECRET   Service account client secret (ae_sa_sk_...).
    CONSOLE_ENV_LABEL     Label shown in the UI header, e.g. "prod". Default: "local"
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(message)s")
logger = logging.getLogger("ops-console")

API_BASE = os.environ.get("AGENT_API_BASE", "https://agentengine.mongodb.com").rstrip("/")
PROJECT_ID = os.environ.get("AGENT_PROJECT_ID", "")
WORKSPACE_ID = os.environ.get("AGENT_WORKSPACE_ID", "")
CLIENT_ID = os.environ.get("AGENT_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("AGENT_CLIENT_SECRET", "")
ENV_LABEL = os.environ.get("CONSOLE_ENV_LABEL", "local")

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
EXECUTION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
PUBLIC_DIR = Path(__file__).parent / "public"


class TokenProvider:
    """Client-credentials access token, cached and refreshed shortly before it expires."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self._token = ""
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return bool(CLIENT_ID and CLIENT_SECRET)

    def invalidate(self) -> None:
        self._expires_at = 0.0

    async def headers(self) -> dict[str, str]:
        if not self.enabled:
            return {}
        async with self._lock:
            if time.monotonic() >= self._expires_at - 120:
                resp = await self._client.post(
                    f"{API_BASE}/api/v1/oauth/token",
                    auth=(CLIENT_ID, CLIENT_SECRET),
                    data={"grant_type": "client_credentials"},
                )
                if resp.status_code != 200:
                    logger.error("Token request failed: %s %s", resp.status_code, resp.text[:300])
                    raise HTTPException(502, "Could not authenticate to Agent Engine")
                body = resp.json()
                self._token = body["access_token"]
                self._expires_at = time.monotonic() + float(body.get("expires_in", 3600))
                logger.info("Obtained Agent Engine access token")
        return {"Authorization": f"Bearer {self._token}"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not PROJECT_ID or not WORKSPACE_ID:
        raise RuntimeError("AGENT_PROJECT_ID and AGENT_WORKSPACE_ID must be set")
    timeout = httpx.Timeout(connect=10, read=600, write=30, pool=10)
    async with httpx.AsyncClient(timeout=timeout) as client:
        app.state.http = client
        app.state.tokens = TokenProvider(client)
        logger.info(
            "Proxying to %s (project %s, workspace %s, auth %s)",
            API_BASE, PROJECT_ID, WORKSPACE_ID, "on" if app.state.tokens.enabled else "off",
        )
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)


def _session_id(request: Request) -> str:
    sid = request.headers.get("x-session-id", "")
    if not SESSION_ID_RE.match(sid):
        raise HTTPException(400, "Missing or invalid X-Session-ID header")
    return sid


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


@app.get("/api/config")
async def config() -> dict:
    return {"environment": ENV_LABEL}


@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request) -> StreamingResponse:
    """Stream the agent's answer (Server-Sent Events, passed through unchanged)."""
    sid = _session_id(request)
    client: httpx.AsyncClient = request.app.state.http
    tokens: TokenProvider = request.app.state.tokens
    url = f"{API_BASE}/api/v1/projects/{PROJECT_ID}/workspaces/{WORKSPACE_ID}/invokeStream"

    for attempt in range(2):
        headers = {"X-Session-ID": sid, "Accept": "text/event-stream", **await tokens.headers()}
        upstream = await client.send(
            client.build_request("POST", url, json={"message": body.message}, headers=headers),
            stream=True,
        )
        if upstream.status_code == 401 and tokens.enabled and attempt == 0:
            await upstream.aclose()
            tokens.invalidate()  # token revoked or expired early: fetch a new one and retry once
            continue
        break

    if upstream.status_code != 200:
        detail = (await upstream.aread()).decode(errors="replace")[:500]
        await upstream.aclose()
        logger.warning("invokeStream returned %s: %s", upstream.status_code, detail)
        raise HTTPException(upstream.status_code, detail or "Agent Engine request failed")

    return StreamingResponse(
        upstream.aiter_raw(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-Session-ID": sid},
        background=BackgroundTask(upstream.aclose),
    )


@app.post("/api/cancel/{execution_id}")
async def cancel(execution_id: str, request: Request) -> dict:
    if not EXECUTION_ID_RE.match(execution_id):
        raise HTTPException(400, "Invalid execution id")
    client: httpx.AsyncClient = request.app.state.http
    tokens: TokenProvider = request.app.state.tokens
    resp = await client.post(
        f"{API_BASE}/api/v1/projects/{PROJECT_ID}/executions/{execution_id}/cancel",
        params={"workspace_id": WORKSPACE_ID},
        headers=await tokens.headers(),
    )
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code, resp.text[:300])
    return resp.json()


# Static UI last, so /api/* and /healthz take precedence.
app.mount("/", StaticFiles(directory=PUBLIC_DIR, html=True), name="ui")
