---
title: API gateway 5xx error rate spike
service: api-gateway
severity: critical
tags: [5xx, errors, nginx, alert-GW-5XX]
owner: platform-team (#platform-oncall)
---

# API gateway 5xx error rate spike

Alert `GW-5XX` fires when the 5xx rate at the edge gateway exceeds 2% of requests over 5 minutes.

## Identify the failing upstream

```bash
kubectl -n gateway logs deploy/edge-gateway --since=10m | grep ' 50[234] ' | awk '{print $7}' | sort | uniq -c | sort -rn | head
```

The top path prefix tells you which upstream service is failing. Open that service's runbook.

## Recent deploy rollback

If the failing upstream was deployed in the last 60 minutes, roll it back:

```bash
kubectl -n <namespace> rollout undo deployment/<service>
```

Rollback does not need approval during an active `GW-5XX` incident. Announce it in `#incidents`.

## Gateway itself unhealthy

If 5xx errors are spread across all upstreams, the gateway pods may be saturated.

1. Check CPU on the "Gateway / Pods" dashboard. Above 80% means saturation.
2. Scale out:

   ```bash
   kubectl -n gateway scale deployment edge-gateway --replicas=10
   ```

3. If 5xx rate does not drop within 10 minutes, page the platform team.
