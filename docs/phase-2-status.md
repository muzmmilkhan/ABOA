# Phase 2: Tools, MCP & Agent Runtime (Status)

Tracks deliverables from [05-Phase-Plan.md](05-Phase-Plan.md#phase-2-tools-mcp--agent-runtime-weeks-68).

| # | Deliverable | Status | Where |
|---|---|---|---|
| 2.1 | Agent worker: Redis Streams consumer, workflow lock, LangGraph Postgres checkpointer | ✅ | `apps/worker/aboa_agents/runtime/{worker,runner,checkpointer}.py`, `main.py` |
| 2.2 | `@agent_node` wrapper: tracing, budget, step recording, retry | ✅ | `runtime/node.py` (RetryPolicy on `TransientError`; approvals become LangGraph interrupts) |
| 2.3 | A2A envelopes + `agent_messages` persistence | ✅ | `aboa_agents/a2a/envelope.py`; a task and a result envelope per step |
| 2.4 | Tool Gateway: permissions, schema validation, idempotency, audit | ✅ | `runtime/gateway.py` (+ per-domain circuit breaker, redaction, approvals) |
| 2.5 | Policy engine (YAML rules) + tests for RULE-01 to RULE-08 | ✅ | `packages/aboa_policy/` (`rules.yaml`, `engine.py`, `permissions.py`) |
| 2.6 | Agent identity JWT minting + MCP-side verification | ✅ | `aboa_common/agent_identity.py` (Ed25519); verified in `aboa_mcp_kit` |
| 2.7 | MCP servers: `mcp-email`, `mcp-crm`, `mcp-knowledge` with mock adapters | ✅ | `mcp-servers/mcp-{email,crm,knowledge}/` on the MCP Python SDK 2.x (`MCPServer`, streamable HTTP) |
| 2.8 | Scheduler service (durable timers) | ✅ | `apps/scheduler/aboa_scheduler/` + migration 0003 (`timers`) + `aboa_common/timers.py` |
| 2.9 | Chaos test: kill worker mid-step → resumes, no duplicate side effects | ✅ | `apps/worker/tests/test_chaos.py` (+ Postgres variant in `test_db_runtime.py`) |

## Exit gate

| Criterion | Status |
|---|---|
| A demo graph with 3 tool calls survives a worker kill | ✅ `test_chaos.py`: the worker is killed at three points (before the side effect; after `crm.upsert` returned but before the gateway recorded it; after the step finished but before the checkpoint). Each time a second worker reclaims the entry, waits out the dead worker's lock, resumes from the checkpoint, and the provider sees **exactly one** upsert. A mutation check (wiping the server's idempotency store) makes the test fail with 2 upserts, so it does detect duplicates. Postgres variant runs in CI. |
| An unpermitted tool call is blocked and audited | ✅ `agent:knowledge` calling `crm.upsert` → `ToolNotPermitted`, invocation `blocked`, audit `tool.denied` (`reason: not_permitted`), workflow `NEEDS_ATTENTION`, provider untouched (`test_runtime.py`, `test_gateway.py`, `test_db_runtime.py`). |
| Policy test suite is green | ✅ `packages/aboa_policy/tests/test_policy_rules.py`: 24 rule cases plus a guard that fails if any RULE-01 to RULE-08 has no case. |

Local run: 164 passed, 26 skipped (Postgres tests), 83% coverage. The 26 Postgres tests run in CI.

## How a tool call flows

```
node (@agent_node) ─ ctx.call_tool("crm.upsert", args)
  └─ ToolGateway
       1 permission  (tenant override → default matrix; deny ⇒ blocked + audit)
       2 schema      (JSON Schema published by the MCP server)
       3 policy      (rules.yaml; DENY > REQUIRE_APPROVAL > ALLOW)
       4 invocation  get-or-create on sha256(workflow, step, tool, args) — succeeded ⇒ return stored result
       5 approval    open approval + interrupt, or continue if APPROVED/EDITED
       6 call        circuit breaker → MCP (agent JWT + same idempotency key in _meta)
       7 record      result, redacted copy, latency, audit — one transaction
  MCP server (aboa_mcp_kit): verify JWT (sig, aud, exp, scope ∋ tool; tenant from token)
                             side effect ⇒ idempotency key required, stored result on repeat
```

## Design notes (decisions made while building)

- **Two idempotency layers.** The gateway stores the full tool result in `tool_invocations.result` (new column, migration 0003) and returns it on replay; `result_redacted` stays the display/audit copy. MCP servers also deduplicate by key (Redis, 30 days). One gap remains: if a worker dies after the tool returned but before the gateway recorded it, *and* the server has also lost the key, a side effect can repeat. Server keys live in Redis with AOF persistence; real adapters should also pass the key to providers that support it.
- **Deny wins, approval accumulates.** A `deny` permission or DENY rule always blocks. An `approval` permission turns ALLOW into REQUIRE_APPROVAL, and approval reasons from every matched rule are shown together.
- **Approvals are verified in the store, not taken from the resume payload.** The resume command only wakes the graph; the gateway checks the approval row's status. A stray or forged resume re-parks the workflow.
- **The runner's status changes are compare-and-set**, so an operator's pause or cancel always wins. Nodes check for a halt at every boundary, and a resume continues from the checkpoint without re-running finished steps.
- **Poison handling counts failures, not deliveries.** Deliveries also grow while another worker holds the lock, so counting them would dead-letter healthy long-running workflows.
- **Checkpoints live in their own schema** (`langgraph`). The app role gets full DML there without any extra rights in `public` (where `audit_log` stays append-only).
- **Agent keys:** Ed25519 key pair; only the worker has the private key and MCP servers get only the public key. In compose a one-shot `agent-keys` service generates a dev key pair into two separate volumes.
- **Unknown workflow types** (including `sales_inquiry` until Phase 3) go to `NEEDS_ATTENTION` with a clear error instead of failing silently.
- **Scheduler** uses one leader (Redis lease) and at-least-once firing (XADD → mark fired → ZREM). It rebuilds the Redis index from Postgres when it takes over leadership and every 5 minutes. It also re-enqueues runnable workflows that have made no progress for 10 minutes, which covers an API commit whose enqueue failed (ADR-003).
  Consequence on the local stack: the seeded `RUNNING` sample (`sales_inquiry`, which has no graph until Phase 3) moves to `NEEDS_ATTENTION` ("no graph registered") about 10 minutes after `make up`. This is the intended handling for a stuck workflow.
- **`mcp/` → `mcp-servers/`.** pytest's importlib mode registered the repo's `mcp/` directory as a namespace package named `mcp`, which shadowed the MCP SDK. A hyphenated directory name can't be imported, so it can't clash.
- **One runtime image** (`aboa/runtime:local`) bundles the worker, scheduler, MCP servers and the migrate step (`SERVICE_PACKAGE` takes a list), with no dev/test packages.
- The demo knowledge base is a two-entry **placeholder corpus** that is clearly labelled and describes no real product. Real documents arrive with ingestion in Phase 3.

## Not verified in the build environment

The sandbox blocks listening sockets and the Docker daemon, so the following has not run here:

- the 26 Postgres tests (including the 6 new runtime tests: demo, approvals, tenant isolation, blocked call, chaos with `AsyncPostgresSaver`, timer repository) run in CI;
- the compose stack with the new services (`docker compose config` validates; `make up` will build the runtime image).

Migration 0003 was applied in PostgreSQL 16 single-user mode, and both SECURITY DEFINER functions returned the expected rows.
