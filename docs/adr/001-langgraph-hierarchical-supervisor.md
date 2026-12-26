# ADR-001: LangGraph hierarchical supervisor for agent orchestration

- **Status:** Accepted
- **Date:** 2026-12-26
- **References:** HLD section 14

## Context

Workflows are long-running (days), need human approval pauses, must survive crashes, and involve eight specialist agents that need clear boundaries.

## Decision

Use LangGraph with one Business Operations Supervisor graph that delegates to specialist-agent subgraphs. State is checkpointed to PostgreSQL after every node. HITL uses `interrupt()`.

## Consequences

+ Explicit, inspectable state graphs; built-in checkpointing and interrupts; easy plan visualisation in the Control Center.
- Couples the runtime to LangGraph's APIs. This is mitigated by keeping agent logic in plain functions behind the `@agent_node` wrapper.
