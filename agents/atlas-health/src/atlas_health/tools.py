"""Read-only Atlas tools. They run in the tool sandbox, where the Atlas credentials live."""

from __future__ import annotations

import json

from agent_engine_sdk_langgraph import App

from atlas_health import atlas_api
from atlas_health.atlas_api import AtlasApiError
from atlas_health.storage import StorageError, storage_usage

# Measurements Atlas exposes for Flex clusters (connections, logical size,
# network, opcounters). Dedicated clusters expose more; we keep the common set.
METRICS = [
    "CONNECTIONS",
    "LOGICAL_SIZE",
    "NETWORK_BYTES_IN",
    "NETWORK_BYTES_OUT",
    "OPCOUNTER_QUERY",
    "OPCOUNTER_INSERT",
    "OPCOUNTER_UPDATE",
    "OPCOUNTER_DELETE",
]


def _err(exc: Exception) -> str:
    return json.dumps({"error": str(exc)})


def _find_cluster(name: str) -> dict:
    """Return a normalised view of a Flex or dedicated cluster."""
    pid = atlas_api.project_id()
    try:
        c = atlas_api.get(f"groups/{pid}/flexClusters/{name}", version=atlas_api.V_FLEX)
        kind = "FLEX"
    except AtlasApiError:
        c = atlas_api.get(f"groups/{pid}/clusters/{name}", version=atlas_api.V_DEFAULT)
        kind = c.get("clusterType", "DEDICATED")
    return {
        "name": c.get("name"),
        "type": kind,
        "state": c.get("stateName"),
        "mongodb_version": c.get("mongoDBVersion"),
        "provider": (c.get("providerSettings") or {}).get("backingProviderName")
        or (c.get("providerSettings") or {}).get("providerName"),
        "region": (c.get("providerSettings") or {}).get("regionName"),
        "termination_protection": c.get("terminationProtectionEnabled"),
        "created": c.get("createDate"),
        "connection_host": (c.get("connectionStrings") or {}).get("standardSrv"),
    }


def register(app: App) -> None:
    @app.tool()
    def get_cluster_status(cluster_name: str) -> str:
        """Return the current status of one Atlas cluster in the project.

        Includes state (IDLE, UPDATING, ...), cluster type, MongoDB version, provider
        and region. Use it first for any question about a cluster.

        Args:
            cluster_name: The Atlas cluster name, e.g. "ops-runbook-assistant".
        """
        try:
            return json.dumps(_find_cluster(cluster_name))
        except AtlasApiError as exc:
            return _err(exc)

    @app.tool()
    def list_open_alerts(cluster_name: str = "") -> str:
        """List the open Atlas alerts in the project, optionally for one cluster.

        Each alert has its type, status, the metric and current value when Atlas
        reports one, and when it was created and last notified.

        Args:
            cluster_name: Optional cluster name to keep only that cluster's alerts.
        """
        try:
            pid = atlas_api.project_id()
            body = atlas_api.get(f"groups/{pid}/alerts", params={"status": "OPEN"})
        except AtlasApiError as exc:
            return _err(exc)
        alerts = []
        for a in body.get("results", []):
            if cluster_name and a.get("clusterName") not in (cluster_name, None):
                continue
            current = a.get("currentValue") or {}
            alerts.append(
                {
                    "event_type": a.get("eventTypeName"),
                    "status": a.get("status"),
                    "cluster": a.get("clusterName"),
                    "host": a.get("hostnameAndPort"),
                    "metric": a.get("metricName"),
                    "current_value": current.get("number"),
                    "units": current.get("units"),
                    "created": a.get("created"),
                    "last_notified": a.get("lastNotified"),
                }
            )
        return json.dumps({"open_alerts": alerts, "count": len(alerts)})

    @app.tool()
    def get_cluster_metrics(cluster_name: str, period: str = "PT1H") -> str:
        """Return recent metrics for one cluster: connections, logical size, network, opcounters.

        For each metric returns the latest value, min and max over the period, and units.

        Args:
            cluster_name: The Atlas cluster name.
            period: ISO-8601 duration to look back, e.g. "PT1H" (1 hour) or "P1D" (1 day).
        """
        try:
            if _find_cluster(cluster_name)["type"] == "FLEX":
                return json.dumps(
                    {
                        "cluster": cluster_name,
                        "available": False,
                        "reason": "Atlas exposes no process metrics for Flex clusters "
                        "(no processes, no measurements API). Use get_storage_usage for data size.",
                    }
                )
            return json.dumps(_cluster_metrics(cluster_name, period))
        except AtlasApiError as exc:
            return _err(exc)

    @app.tool()
    def get_storage_usage(cluster_name: str) -> str:
        """Return the on-disk size of each database in a cluster and the total.

        For Flex clusters also returns the 5 GB storage limit and the percentage used.
        Use it for disk, storage or data size questions.

        Args:
            cluster_name: The Atlas cluster name.
        """
        try:
            cluster = _find_cluster(cluster_name)
            return json.dumps(storage_usage(cluster))
        except (AtlasApiError, StorageError) as exc:
            return _err(exc)


def _cluster_metrics(cluster_name: str, period: str) -> dict:
    """Measurements of the cluster's primary process (dedicated clusters only)."""
    pid = atlas_api.project_id()
    processes = atlas_api.get(f"groups/{pid}/processes").get("results", [])
    mine = [
        p
        for p in processes
        if cluster_name.lower() in (p.get("userAlias") or p.get("hostname") or "").lower()
    ]
    primary = next((p for p in mine if p.get("typeName") == "REPLICA_PRIMARY"), mine[0] if mine else None)
    if not primary:
        raise AtlasApiError(f"No monitored process found for cluster '{cluster_name}'")
    body = atlas_api.get(
        f"groups/{pid}/processes/{primary['id']}/measurements",
        params={"granularity": "PT5M", "period": period, "m": METRICS},
    )
    out = {"cluster": cluster_name, "process": primary.get("userAlias") or primary.get("id"),
           "period": period, "metrics": {}}
    for m in body.get("measurements", []):
        points = [p["value"] for p in m.get("dataPoints", []) if p.get("value") is not None]
        if not points:
            continue
        out["metrics"][m["name"]] = {
            "latest": points[-1],
            "min": min(points),
            "max": max(points),
            "units": m.get("units"),
        }
    return out
