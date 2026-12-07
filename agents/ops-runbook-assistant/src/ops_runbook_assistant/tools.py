"""Tool definitions for the ops runbook assistant. All tools are read-only."""

from __future__ import annotations

import json

from agent_engine_sdk_langgraph import App

from ops_runbook_assistant import runbook_store


def register(app: App) -> None:
    @app.tool()
    def search_runbooks(query: str, service: str = "", top_k: int = 5) -> str:
        """Search the operations runbooks for sections relevant to a question.

        Always call this before answering an operational question. Use specific terms
        from the question (error messages, alert names, symptoms, component names).

        Args:
            query: Natural-language description of the problem or task.
            service: Optional service name to restrict the search (e.g. "mongodb", "kafka").
                Leave empty unless the user clearly names one service.
            top_k: Number of sections to return (1-10).
        """
        top_k = max(1, min(int(top_k), 10))
        try:
            hits = runbook_store.search(query, service=service, top_k=top_k)
        except Exception as exc:
            return json.dumps({"error": f"Runbook search failed: {exc}"})
        if not hits and service:
            hits = runbook_store.search(query, top_k=top_k)
            if hits:
                return json.dumps(
                    {"note": f"No match for service '{service}'; showing all services.", "results": hits}
                )
        return json.dumps({"results": hits})

    @app.tool()
    def get_runbook(runbook_id: str) -> str:
        """Return the full text of one runbook by its runbook_id (from search or list results).

        Use when the user needs the complete procedure, or when search results show only
        part of a multi-step procedure and the surrounding steps matter.
        """
        try:
            runbook = runbook_store.get_runbook(runbook_id)
        except Exception as exc:
            return json.dumps({"error": f"Runbook lookup failed: {exc}"})
        if not runbook:
            return json.dumps({"error": f"No runbook with id '{runbook_id}'"})
        return json.dumps(runbook, default=str)

    @app.tool()
    def list_runbooks(service: str = "") -> str:
        """List available runbooks (id, title, service, severity, tags), optionally for one service.

        Use when the user asks what runbooks exist, or to discover service names.
        """
        try:
            return json.dumps({"runbooks": runbook_store.list_runbooks(service)}, default=str)
        except Exception as exc:
            return json.dumps({"error": f"Runbook listing failed: {exc}"})
