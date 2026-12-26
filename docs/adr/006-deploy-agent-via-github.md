# ADR-006: Deployment Agent acts only through GitHub, never with direct cloud write access

- **Status:** Accepted
- **Date:** 2026-12-26
- **References:** HLD section 14

## Context

An AI agent analysing and acting on deployments must not be able to change production infrastructure outside the audited pipeline.

## Decision

The Deployment Agent gets read-only cloud and GitHub scopes plus `workflow_dispatch` on a server-side allow-list (retry, smoke, rollback). Production dispatch always requires human approval.

## Consequences

+ Every change stays in the pipeline with reviews, approvals, and audit; blast radius is bounded.
- The agent cannot hot-fix directly. That is intentional, and remediation is recommended for humans to apply.
