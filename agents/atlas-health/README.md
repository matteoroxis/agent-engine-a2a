# atlas-health

Read-only agent that reports the live state of the MongoDB Atlas clusters in the
OpsAssistant project: cluster status, open alerts and recent metrics. It is owned by
the DBA team and reachable only from `incident-desk` over A2A.

- Skill: `cluster-health` (see `agent.yaml`).
- Tools (tool sandbox): `get_cluster_status`, `list_open_alerts`, `get_cluster_metrics`,
  `get_storage_usage`. On Flex clusters Atlas has no process metrics (the process list
  is empty), so `get_cluster_metrics` reports them as unavailable and
  `get_storage_usage` reads database sizes with `listDatabases` through the agent's
  own database user.
- Credentials: an Atlas service account with **Project Read Only**, stored as
  workspace-scoped secrets of this workspace only:

  ```bash
  agentengine secret set ATLAS_CLIENT_ID --workspace-scope
  agentengine secret set ATLAS_CLIENT_SECRET --workspace-scope
  agentengine secret set ATLAS_PROJECT_ID --workspace-scope
  agentengine secret set LLM_API_KEY --workspace-scope
  agentengine secret set MONGODB_URI --workspace-scope   # store DB only
  ```

  The service account's API access list must include the Agent Engine egress IPs
  (see the network egress page of the Agent Engine docs).
- Requests that do not carry the coordinator's `a2a-caller-workspace` are refused
  (`caller_guard.py`), including direct invocations from the Playground or CLI.
