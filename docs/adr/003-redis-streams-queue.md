# ADR-003: Redis Streams for work distribution

- **Status:** Accepted
- **Date:** 2026-12-26
- **References:** HLD section 14

## Context

Agent workers need at-least-once task delivery, consumer groups, and reclaim of stuck work, portable across AWS, Azure, and GCP.

## Decision

Use Redis Streams with consumer groups (`XREADGROUP`/`XAUTOCLAIM`). Redis is already required for working memory and locks.

## Consequences

+ No extra managed service; identical behaviour on ElastiCache, Azure Cache, and Memorystore.
- Lower throughput ceiling and weaker durability than Kafka. Postgres checkpoints remain the source of truth, so a lost stream message is recoverable by re-enqueueing non-terminal workflows.
