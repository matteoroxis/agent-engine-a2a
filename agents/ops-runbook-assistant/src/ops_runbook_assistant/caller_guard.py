"""Refuse requests that do not come from an allowed A2A caller.

The Orchestration Engine already enforces ``a2a.allowed_callers`` on A2A calls.
A direct invocation of this workspace (Playground, CLI, a project token) skips
that check, so the agent checks the caller itself.

The OE stamps ``a2a-caller-workspace`` on every A2A dispatch, and the gateway
rejects custom headers with the ``a2a-`` prefix from outside callers, so the
header cannot be forged by a direct caller. The allowed list is read from
agent.yaml, so there is one source of truth.
"""

from __future__ import annotations

from agent_engine_runner_shared.context import get_all_custom_headers
from agent_engine_sdk_langgraph import App

REFUSAL = (
    "The runbook assistant only answers requests routed through the incident desk. "
    "Ask your question in the ops console."
)


def caller_allowed(app: App) -> bool:
    allowed = [c for c in app.agent_config.a2a.allowed_callers if c]
    if not allowed:
        return True
    # get_all_custom_headers() is the only accessor that keeps the platform's a2a-* headers.
    caller = get_all_custom_headers().get("a2a-caller-workspace", "")
    return caller in allowed
