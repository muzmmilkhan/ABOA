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
| – | [ADRs](docs/adr/README.md) · [Phase 0](docs/phase-0-status.md) · [Phase 1](docs/phase-1-status.md) status | Decisions and current progress |

## Repository layout

```
apps/
  api/          FastAPI service (aboa_api)
  worker/       LangGraph agent runtime (aboa_agents)
  scheduler/    durable timers
  ingestion/    email ingestion + knowledge indexing
  web/          Operations Control Center (React + Vite)
mcp/            one MCP server per integration domain (email, crm, calendar, research,
                knowledge, docs, tasks, devops)
packages/       aboa_common (shared: db, bus, audit, telemetry), aboa_policy, aboa_testing (fixtures)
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
make up        # full local stack via Docker Compose → http://localhost:8080
```

Sign in with dev login as one of the seeded users: `rep@aboa.local`, `approver@aboa.local`, `admin@aboa.local`, `viewer@aboa.local`, `auditor@aboa.local`, `platform@aboa.local`.

Running pieces without Docker (needs local Postgres with pgvector and Redis; see `.env.example`):

```bash
uv run python -m aboa_common.db.migrate upgrade && uv run python -m aboa_common.db.seed
uv run uvicorn --factory aboa_api.main:app --reload    # API :8000, docs at /docs
cd apps/web && npm run dev                              # Control Center :5173 (proxies /api)
```

Database tests: point `ABOA_TEST_DATABASE_URL` at a superuser URL, e.g.
`postgresql+asyncpg://postgres:postgres@localhost:5432/postgres`. Each run creates and drops its own database.

Requirement IDs (`BR-xx`, `RULE-xx`, `US-xx`, `FR-*`, `NFR-xx`) are consistent across all documents. Reference them in PRs.
