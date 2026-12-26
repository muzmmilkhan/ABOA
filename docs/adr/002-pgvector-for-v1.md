# ADR-002: pgvector instead of a dedicated vector database for v1

- **Status:** Accepted
- **Date:** 2026-12-26
- **References:** HLD section 14

## Context

Semantic, episodic, and long-term memory all need vector search alongside relational metadata (tenant, customer, provenance, validity).

## Decision

Use PostgreSQL 16 + pgvector (HNSW) for all embeddings in v1. Access goes through a `VectorStore` interface.

## Consequences

+ One datastore, transactional consistency, RLS tenant isolation, and support on all three managed Postgres offerings.
- Scale ceiling is lower than a dedicated store. Revisit (e.g. Qdrant) if chunk count exceeds ~50M or p95 retrieval exceeds 150 ms. Open question PRD Q4.
