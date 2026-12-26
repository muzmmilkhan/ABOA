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
| – | [ADRs](docs/adr/README.md) · [Phase 0 status](docs/phase-0-status.md) | Decisions and current progress |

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
packages/       aboa_common (shared), aboa_policy (policy engine)
infra/          Terraform modules/stacks/envs for aws, azure, gcp
deploy/         Dockerfiles and Docker Compose
evals/          golden datasets for agent evaluation
docs/           BRD, PRD, HLD, LLD, phase plan, ADRs
```

## Getting started

Prerequisites: [uv](https://docs.astral.sh/uv/), Node 24+, Docker.

```bash
make setup     # Python + web deps, git hooks
make check     # lint, typecheck, tests (what CI runs)
uv run uvicorn aboa_api.main:app --reload       # API on :8000 → /api/v1/health/live
cd apps/web && npm run dev                       # Control Center on :5173
```

Requirement IDs (`BR-xx`, `RULE-xx`, `US-xx`, `FR-*`, `NFR-xx`) are consistent across all documents. Reference them in PRs.
