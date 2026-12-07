---
title: MongoDB disk usage above 85%
service: mongodb
severity: high
tags: [disk, storage, alert-MDB-DISK-85]
owner: dba-team (#dba-oncall)
---

# MongoDB disk usage above 85%

Alert `MDB-DISK-85` fires when the data volume of any replica set member exceeds 85% usage
for more than 10 minutes. At 95% the member risks becoming read-only.

## Triage

1. Identify the affected member from the alert labels (`host`, `replset`).
2. Check volume usage on the host:

   ```bash
   df -h /var/lib/mongodb
   ```

3. Find the largest databases and collections:

   ```javascript
   db.adminCommand({ listDatabases: 1, nameOnly: false }).databases
     .sort((a, b) => b.sizeOnDisk - a.sizeOnDisk).slice(0, 5)
   ```

4. Check whether the oplog window is abnormally large:

   ```javascript
   rs.printReplicationInfo()
   ```

## Mitigation

### Remove expired log collections

Collections in the `audit_archive` database older than 30 days can be dropped without approval.

```javascript
use audit_archive
db.getCollectionNames().filter(n => n < "events_" + new Date(Date.now() - 30*864e5).toISOString().slice(0,10).replace(/-/g,""))
```

Review the list, then drop each collection with `db.<name>.drop()`.

### Expand the volume

If usage is still above 85% after cleanup, expand the EBS volume by 25%. This requires approval
from the DBA on-call. Follow the "Expand EBS volume" procedure in the platform runbooks and then run:

```bash
sudo xfs_growfs /var/lib/mongodb
```

### Compact (last resort)

Running `compact` blocks the member. Only run it on a SECONDARY after stepping it out of
the load balancer, and never on the PRIMARY.

## Escalation

If usage exceeds 95% or mitigation fails within 30 minutes, page the DBA team in `#dba-oncall`.
