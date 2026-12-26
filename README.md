# ABOA: Autonomous Business Operations Agent

An AI "Digital Operations Employee" that runs business workflows end to end (email → research → CRM → reply → follow-up → meeting) using a team of LangGraph agents, MCP tools, and human approval gates. It deploys to AWS, Azure, and GCP from one architecture.

## Documentation

| # | Document | Purpose |
|---|---|---|
| 1 | [BRD](docs/01-BRD.md) | Business problem, objectives, KPIs, scope, business rules, risks |
| 2 | [PRD](docs/02-PRD.md) | Personas, user stories, functional & non-functional requirements |
| 3 | [HLD](docs/03-HLD.md) | Architecture, agents, memory, security, multi-cloud, CI/CD |
| 4 | [LLD](docs/04-LLD.md) | Schema, APIs, graphs, policies, MCP, Docker, Terraform, pipelines |
| 5 | [Phase Plan](docs/05-Phase-Plan.md) | 9 phases / 24 weeks with exit gates |
| – | [ADRs](docs/adr/README.md) · [Phase 0](docs/phase-0-status.md) · [Phase 1](docs/phase-1-status.md) · [Phase 2](docs/phase-2-status.md) status | Decisions and current progress |

## Repository layout

```
apps/
  api/          FastAPI service (aboa_api)
  worker/       LangGraph agent runtime (aboa_agents)
  scheduler/    durable timers
  ingestion/    email ingestion + knowledge indexing
  web/          Operations Control Center (React + Vite)
mcp-servers/    one MCP server per integration domain (email, crm, calendar, research,
                knowledge, docs, tasks, devops)
packages/       aboa_common (shared: db, bus, audit, telemetry, agent identity), aboa_policy,
                aboa_mcp_kit (MCP server plumbing), aboa_testing (fixtures)
infra/          Terraform modules/stacks/envs for aws, azure, gcp
deploy/         Dockerfiles and Docker Compose
evals/          golden datasets for agent evaluation
docs/           BRD, PRD, HLD, LLD, phase plan, ADRs
```

## Getting started

Prerequisites: [uv](https://docs.astral.sh/uv/), Node 24+, Docker.

```bash
make setup     # Python + web deps, git hooks
make check     # lint, typecheck, tests (what CI runs; DB tests need ABOA_TEST_DATABASE_URL)
make up        # full local stack via Docker Compose → http://localhost:58080
```

Sign in with dev login as one of the seeded users: `rep@aboa.local`, `approver@aboa.local`, `admin@aboa.local`, `viewer@aboa.local`, `auditor@aboa.local`, `platform@aboa.local`.

**Try the agent runtime (Phase 2):** in the Control Center, start a workflow of type
`demo_inquiry` with autonomy **L2** and trigger `{"message_id": "msg-demo-1"}`. The worker runs
three tool calls through the Tool Gateway and the mock MCP servers (read an email, search the
knowledge base, upsert the CRM contact) and the workflow completes. At **L1** the CRM write
needs approval and the workflow parks in `WAITING_APPROVAL` (the approval UI arrives in Phase 3).
`docker compose -f deploy/compose/docker-compose.yml logs -f worker` shows the runtime.

Running pieces without Docker (needs local Postgres with pgvector and Redis; see `.env.example`):

```bash
uv run --frozen python -m aboa_common.db.migrate upgrade && uv run --frozen python -m aboa_common.db.seed
uv run --frozen python -m aboa_agents.runtime.checkpointer setup  # owner URL, once
uv run --frozen uvicorn --factory aboa_api.main:app --reload   # API :8000, docs at /docs
cd apps/web && npm run dev                              # Control Center :5173 (proxies /api)
uv run --frozen python -m aboa_agents.main                      # agent worker
uv run --frozen python -m aboa_scheduler.main                   # timers + stall sweep
uv run --frozen python -m aboa_mcp_crm.server                   # likewise mcp_email, mcp_knowledge
```

Database tests: point `ABOA_TEST_DATABASE_URL` at a superuser URL, e.g.
`postgresql+asyncpg://postgres:postgres@localhost:5432/postgres`. Each run creates and drops its own database.

### Dependencies and package mirrors

Lockfiles must reference public registries only (CI enforces this with `make check-lockfiles`).
If your machine uses a package mirror (`UV_INDEX_URL`, npm `registry`):

- Change Python deps with `uv add`/`uv remove`, then run **`make lock`** (relocks against public PyPI).
- `make` targets run uv frozen, so they never rewrite `uv.lock`. When running uv yourself, use
  `uv run --frozen ...` (or `export UV_FROZEN=1`); plain `uv run` relocks against your mirror.
- npm needs nothing extra: it swaps `registry.npmjs.org` in the lockfile for your configured registry.

Requirement IDs (`BR-xx`, `RULE-xx`, `US-xx`, `FR-*`, `NFR-xx`) are consistent across all documents. Reference them in PRs.
