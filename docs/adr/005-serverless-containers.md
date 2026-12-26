# ADR-005: Serverless containers as default runtime

- **Status:** Accepted
- **Date:** 2026-12-26
- **References:** HLD section 14

## Context

The same images must run on AWS, Azure, and GCP with minimal operations overhead for a small platform team.

## Decision

Default runtimes: ECS Fargate (AWS), Azure Container Apps, Cloud Run. Kubernetes (EKS/AKS/GKE) is an optional later path.

## Consequences

+ Low ops burden; native revisions enable fast rollback; consistent container contract.
- Some platform limits (request timeouts, long-lived consumers on Cloud Run need min-instances / always-on CPU). Workers are configured accordingly.
