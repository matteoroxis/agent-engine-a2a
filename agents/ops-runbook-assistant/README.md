# Ops Runbook Assistant

An Atlas Agent Engine agent (LangGraph + Claude) that answers operations questions from
Markdown runbooks using hybrid RAG (Atlas Vector Search + Atlas Search, fused with RRF).
The agent is read-only: it answers and cites sources, it never executes anything.

## How it works

```
runbooks/*.md ──► ingest-runbooks ──► MongoDB  ops_assistant.runbooks        (full runbooks)
                  (chunk by H2/H3,              ops_assistant.runbook_chunks  (chunks + embeddings)
                   Voyage embeddings)            + vector index + full-text index

Playground ──► agent ──► tools: search_runbooks / get_runbook / list_runbooks
```

| File | Purpose |
|---|---|
| `src/ops_runbook_assistant/ingest.py` | Parse front matter, chunk Markdown, incremental sync |
| `src/ops_runbook_assistant/runbook_store.py` | Mongo client, Voyage embeddings, search indexes, hybrid search |
| `src/ops_runbook_assistant/tools.py` | Agent tools |
| `src/ops_runbook_assistant/system_message.py` | Answering rules (grounding, citations, risky-step warnings) |
| `runbooks/` | Runbook source folder (sample runbooks included) |

## Writing runbooks

One Markdown file per runbook, anywhere under `runbooks/`. Optional front matter:

```yaml
---
title: MongoDB disk usage above 85%
service: mongodb          # defaults to the parent folder name
severity: high
tags: [disk, alert-MDB-DISK-85]
owner: dba-team (#dba-oncall)
---
```

Use `##` headings for sections (triage, mitigation, escalation…): each section becomes
one retrievable chunk. Put alert IDs and error strings in the text or tags so the
full-text side of the search can match them exactly.

## Ingesting

Run inside the app container (it has `uv` and the local `MONGODB_URI`):

```bash
docker compose -f .agentengine/docker-compose.dev.yml exec app uv run ingest-runbooks            # incremental
docker compose -f .agentengine/docker-compose.dev.yml exec app uv run ingest-runbooks --force    # re-embed all
docker compose -f .agentengine/docker-compose.dev.yml exec app uv run ingest-runbooks --dry-run  # chunk preview
```

Unchanged runbooks are skipped (content hash); runbooks deleted from the folder are
removed from the database.

## Running locally, deploying

See the [project README](../../README.md) for local development (agent stack + ops console)
and the step-by-step deploy to Atlas Agent Engine.

## Tests

```bash
docker compose -f .agentengine/docker-compose.dev.yml exec app uv run pytest -q tests
```
