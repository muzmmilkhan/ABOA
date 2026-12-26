# Phase 1: Core Platform & Data (Status)

Tracks deliverables from [05-Phase-Plan.md](05-Phase-Plan.md#phase-1-core-platform--data-weeks-35).

| # | Deliverable | Status | Where |
|---|---|---|---|
| 1.1 | FastAPI app: config, DI, health, Problem Details | ✅ | `apps/api/aboa_api/{main,config,deps,errors}.py`, `routers/health.py` (readiness checks Postgres + Redis) |
| 1.2 | PostgreSQL schema + Alembic migrations, RLS | ✅ | `packages/aboa_common/aboa_common/db/migrations/` (0001 core, 0002 pgvector memory) |
| 1.3 | Redis: streams, locks, pub/sub | ✅ | `aboa_common/bus/{streams,locks,events}.py` |
| 1.4 | OIDC login, JWT, RBAC | ✅ | `aboa_api/auth/`; SPA PKCE via `oidc-client-ts` |
| 1.5 | Workflow CRUD + lifecycle; WebSocket hub | ✅ | `routers/workflows.py`, `services/workflow_service.py`, `realtime/hub.py` |
| 1.6 | Audit log with hash chain | ✅ | `aboa_common/audit.py`; `GET /audit`, `GET /audit/verify` |
| 1.7 | OpenTelemetry baseline | ✅ | `aboa_common/telemetry.py` (JSON logs with trace ids; OTLP export when configured) |
| 1.8 | Control Center: auth, layout, Workflows list/detail | ✅ | `apps/web/src/` (live updates over WebSocket) |
| 1.9 | Docker Compose v1 | ✅ (not run locally) | `deploy/compose/docker-compose.yml`, `deploy/docker/` |

## Exit gate

| Criterion | Status |
|---|---|
| `docker compose up` gives a login-able UI | ✅ Verified 2026-12-26 on a developer laptop: `make up`, then http://localhost:58080, dev login as `rep@aboa.local`. |
| API tests ≥ 80% coverage | ⬜ Enforced in CI (`--cov-fail-under=80`). Locally DB tests skip, so local coverage reads lower. |
| RLS tenant isolation test passes | ⬜ `packages/aboa_common/tests/test_db_rls.py` runs in CI against pgvector Postgres. |

## Design notes (decisions made while building)

- **App role vs owner.** Migrations run as the schema owner; the app connects as a login role that is a member of `aboa_app` and never owns tables, so RLS always applies. Every transaction sets `app.tenant_id` (transaction-local) via a session event, so tenant context can't leak through the connection pool.
- **Login before tenant is known.** `aboa_resolve_identity()` (SECURITY DEFINER) maps an IdP subject to a pre-provisioned user. First login binds the subject by email only if the IdP marked the email verified and the email is unique across tenants.
- **Dev auth.** `AUTH_MODE=dev` issues local HS256 tokens for seeded users and is refused unless `ENVIRONMENT=dev`. Production uses `AUTH_MODE=oidc` (JWKS-verified RS256/ES256).
- **WebSocket auth** uses a first-message token (not a URL query string) so tokens don't appear in access logs; connections close when the token expires.
- **Lifecycle** transitions are compare-and-set on status (`409` with `current_status` on conflict). `FAILED` is terminal; `retry-step` is admin-only from `NEEDS_ATTENTION` (HLD section 6.1).
- **Migrations execute statement by statement** (`db/sqlscript.py`), because asyncpg prepares every statement and a prepared statement can hold only one command.
- **Typed web client** is generated from the API's OpenAPI spec (`make openapi`); CI fails if either generated file is stale. The generator runs via pinned `npx` because it doesn't yet support TypeScript 6.
- **UI kit.** Tailwind CSS v4 with small local components; shadcn/ui (HLD section 13) can be adopted later without changing pages.

## Fixes found while bringing up the local stack

- Python venv is built at its final path (`/app/.venv`): console-script shebangs hard-code the interpreter path, so the API exited (255) when the venv was copied.
- Dev login no longer uses pydantic `EmailStr`, whose validator rejects special-use domains (`.local`, `.test`) used by seeded users and test fixtures.
- Lockfiles record public registries only (`scripts/check-lockfiles.sh`, enforced in CI; `make lock` relocks against PyPI even when a mirror is configured locally).
- Compose host ports are configurable and default to non-clashing values (web 58080, Postgres 55432, Redis 56379); base images and the npm registry are build args for mirror use.

## Not verified in the build environment

The development sandbox blocked opening any listening socket and the Docker daemon, so these have not yet run anywhere:

- the 20 database-backed tests (RLS, API end-to-end, identity binding, audit tamper detection, WebSocket happy path, migrations round-trip, seed);

Migration 0001 SQL was applied and rolled back successfully in PostgreSQL 16 single-user mode (which does not enforce RLS, so it doesn't count as an isolation test). The first CI run is the real check.
