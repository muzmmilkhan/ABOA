# ADR-004: One MCP server per integration domain

- **Status:** Accepted
- **Date:** 2026-12-26
- **References:** HLD section 14

## Context

Agents call email, CRM, calendar, research, knowledge, docs, tasks, and DevOps tools. Credentials must be isolated, and tools should be reusable by other agents and clients.

## Decision

Each domain is its own MCP server (Streamable HTTP) holding only its own credentials, with provider adapters (real + mock) behind it. All calls pass through the Tool Gateway first.

## Consequences

+ Credential isolation, independent scaling, mock adapters make local dev and CI hermetic.
- More deployable units (8 MCP services). This is mitigated by a shared base image and the generic `compute` module.
