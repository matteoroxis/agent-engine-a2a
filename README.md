# Incident Desk: A2A orchestration on Atlas Agent Engine

Three agents on **MongoDB Atlas Agent Engine** that answer on-call questions together, without
the two specialists knowing about each other:

- **`incident-desk`** (coordinator) receives the question from the ops console, discovers the
  specialist agents by skill and calls them through the project's Orchestration Engine (A2A).
  It has no data and no tools of its own.
- **`ops-runbook-assistant`** (operations team, skill `runbook-procedures`) answers from the
  team's Markdown runbooks with hybrid search (vector + text) on MongoDB Atlas.
- **`atlas-health`** (DBA team, skill `cluster-health`) reports the live state of an Atlas
  cluster from the Atlas Administration API, read-only.

The two specialists accept A2A calls from `incident-desk` only (`allowed_callers`) and refuse
direct invocations (`caller_guard.py`). Each one has its own workspace secrets and egress.
All three agents are read-only.

```
.
├── project-config.yaml                # Agent Engine project settings (memory service; unused)
├── agents/
│   ├── incident-desk/                 # coordinator: LangGraph loop over app.a2a_tools()
│   ├── ops-runbook-assistant/         # runbook RAG agent, runbooks/, ingestion, tests
│   └── atlas-health/                  # Atlas Admin API + listDatabases tools
└── web/                               # ops console: chat UI + auth proxy (hosted by you)
```

## Deploy to Atlas Agent Engine

All three agents must be in the **same Agent Engine project**: A2A does not cross projects.

1. **Register the three workspaces.** In each folder under `agents/`:
   ```bash
   agentengine auth login        # once
   agentengine init
   ```
   Note the workspace ID of `incident-desk`.

2. **Allow the coordinator.** Put that ID in `a2a.allowed_callers` of
   `agents/ops-runbook-assistant/agent.yaml` and `agents/atlas-health/agent.yaml`, in place of
   the ID already there (it belongs to a workspace that no longer exists).

3. **Secrets.** Create every agent secret with `--workspace-scope`, from the agent's folder, and
   pass values through the hidden prompt or `--stdin`:

   | Agent | Workspace secrets |
   |---|---|
   | `incident-desk` | `LLM_API_KEY`, `MONGODB_URI` |
   | `ops-runbook-assistant` | `LLM_API_KEY`, `VOYAGE_API_KEY`, `MONGODB_URI` |
   | `atlas-health` | `LLM_API_KEY`, `MONGODB_URI`, `ATLAS_CLIENT_ID`, `ATLAS_CLIENT_SECRET`, `ATLAS_PROJECT_ID` |

   The project also needs a **project-level** `MONGODB_URI`: the Orchestration Engine reads only
   project secrets and does not start without it. Point it to a database user that can write
   only to `mdb_store_<project id>`, where the platform keeps graph checkpoints. If
   `agentengine atlas setup` created `MONGODB_URI` or `VOYAGE_API_KEY` at project level for the
   runbook agent, move them to that agent's workspace.

   See [agents/atlas-health/README.md](agents/atlas-health/README.md) for the Atlas service
   account (Project Read Only) and its API access list.

4. **Build and deploy** each agent:
   ```bash
   agentengine build
   agentengine deploy
   agentengine status
   ```
   A specialist appears in A2A discovery only after its first run.

5. **Ingest the runbooks** into the Atlas cluster, from a machine whose IP is on the Atlas IP
   access list. The first run creates the search indexes:
   ```bash
   cd agents/ops-runbook-assistant
   ./scripts/ingest-to-atlas.sh
   ```

6. **Smoke test** from `agents/incident-desk` (a question with two agents takes over a minute,
   so use streaming):
   ```bash
   agentengine invoke --stream "Disk almost full alert on cluster <name>: current state and procedure?"
   ```
   A direct `agentengine invoke` on either specialist gets a fixed refusal: that is expected.

7. **Ops console.** Create a service account (invoking agents in an Atlas-backed project
   requires `PROJECT_OWNER`):
   ```bash
   agentengine service-account create ops-console --project-id <project id> --role PROJECT_OWNER
   ```
   In `web/`, copy `.env.example` to `.env.prod` (owner-only permissions, never committed), set
   `AGENT_WORKSPACE_ID` to the `incident-desk` workspace ID, then:
   ```bash
   docker build -t ops-console:0.1.0 .
   docker run -d --name ops-console-prod --restart unless-stopped \
     --env-file .env.prod -p 127.0.0.1:3101:8080 ops-console:0.1.0
   ```
   The console has **no user authentication of its own**: publish it only behind your company
   SSO/VPN.

## Notes

- Atlas Agent Engine is in **public preview**; details change often. Check
  [mongodb.com/docs/agentengine](https://www.mongodb.com/docs/agentengine).
- Every A2A call opens a new session in the called agent and holds one of its sandboxes for
  about ten minutes. Size `scaling.replicas` of the specialists on the questions you expect in
  ten minutes; when all sandboxes are busy, calls get a 503.
- `incident-desk` runs with `durable_workflow: false`: the A2A tools are not recorded by the
  platform, so a durable replay would send the calls again.
- On the platform, `sandboxes.*.secrets` in `agent.yaml` does not filter secrets; separation
  relies on workspace-scoped secrets.
- The runbooks in `agents/ops-runbook-assistant/runbooks/` are **samples**.
