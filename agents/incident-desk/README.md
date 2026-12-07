# incident-desk

The agent the ops console talks to. It holds no data and no system credentials: an
LLM picks specialist agents by skill through A2A discovery and calls them with the
platform A2A tools (`app.a2a_tools()`).

- Calls `ops-runbook-assistant` (skill `runbook-procedures`) and `atlas-health`
  (skill `cluster-health`). Neither of them knows about the other.
- `allowed_callers: ["nobody"]`: no agent can discover or call it back.
- `durable_workflow: false`: the A2A tools are not `app.tool`-wrapped, so a durable
  replay would re-send calls. The agent never interrupts.
- Each A2A call opens a new session in the called agent and holds one of its
  sandboxes for about 10 minutes; the prompt limits calls to one per agent per question.

Secrets (workspace-scoped): `LLM_API_KEY`, `MONGODB_URI` (store DB only).
