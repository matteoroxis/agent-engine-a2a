---
title: Kafka consumer lag on orders pipeline
service: kafka
severity: medium
tags: [lag, consumer, orders, alert-KAFKA-LAG]
owner: streaming-team (#streaming-oncall)
---

# Kafka consumer lag on orders pipeline

Alert `KAFKA-LAG` fires when consumer group `orders-processor` lags more than 50,000
messages on topic `orders.v2` for 15 minutes.

## Check the lag

```bash
kafka-consumer-groups.sh --bootstrap-server kafka-0.internal:9092 \
  --describe --group orders-processor
```

Look at the `LAG` column per partition. Lag on a single partition usually means a stuck
consumer; lag on all partitions means the consumers are under-provisioned or a downstream
dependency is slow.

## Single partition lag

1. Find the consumer that owns the partition in the `CONSUMER-ID` column.
2. Restart that pod only:

   ```bash
   kubectl -n orders delete pod <pod-name>
   ```

3. Lag should start decreasing within 5 minutes.

## All partitions lagging

1. Check the downstream payments API latency on the "Orders / Dependencies" dashboard.
   If p99 > 2s, this is a payments incident: follow the payments runbook instead.
2. Otherwise scale the consumers. The topic has 24 partitions, so never scale above 24 replicas:

   ```bash
   kubectl -n orders scale deployment orders-processor --replicas=12
   ```

## Do not

- Do not reset consumer group offsets. Skipping messages loses orders and requires
  approval from the streaming team lead.
