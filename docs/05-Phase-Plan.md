# Phase Plan / Delivery Roadmap

## Autonomous Business Operations Agent (ABOA)

| Field | Value |
|---|---|
| Document ID | ABOA-PHASE-001 |
| Version | 1.0 |
| Status | Draft for Review |
| Date | 2026-12-26 |
| Traces To | ABOA-BRD-001, ABOA-PRD-001, ABOA-HLD-001, ABOA-LLD-001 |

---

## 1. Overview

The work is split into **9 phases (Phase 0 to Phase 8)** over about **24 weeks**, using 2-week sprints. Each phase ends with a demo and an exit gate. The order is chosen so that there is a working end-to-end slice early (Phase 3), and production engineering is built in steps on top of an application that already works.

```mermaid
gantt
    title ABOA Delivery Roadmap (weeks)
    dateFormat  X
    axisFormat  W%s
    section Foundation
    P0 Foundation & Setup          :p0, 0, 2
    P1 Core Platform & Data        :p1, 2, 3
    section Agents
    P2 Tools, MCP & Agent Runtime  :p2, 5, 3
    P3 MVP Sales Workflow + HITL   :p3, 8, 3
    P4 Full Agent Team & Memory    :p4, 11, 3
    section Production
    P5 Containers & AWS (Terraform):p5, 14, 3
    P6 Azure + GCP & CI/CD Envs    :p6, 17, 3
    P7 Deployment Agent & Safety   :p7, 20, 2
    P8 Hardening, Pilot & Launch   :p8, 22, 2
```

| Phase | Name | Weeks | Release |
|---|---|---|---|
| P0 | Foundation & Setup | 1–2 | — |
| P1 | Core Platform & Data | 3–5 | — |
| P2 | Tools, MCP & Agent Runtime | 6–8 | — |
| P3 | MVP Sales Workflow + HITL | 9–11 | **R1 (MVP)** |
| P4 | Full Agent Team & Memory | 12–14 | **R2** |
| P5 | Containers & AWS Deployment | 15–17 | R2 (AWS) |
| P6 | Azure + GCP & Environment Pipelines | 18–20 | **R3** |
| P7 | Autonomous Deployment Agent & Safety | 21–22 | **R4** |
| P8 | Hardening, Pilot & Launch | 23–24 | **GA** |

---

## Phase 0: Foundation & Setup (Weeks 1–2)

**Goal:** Team, tooling, and design baseline ready.

| # | Deliverable |
|---|---|
| 0.1 | BRD, PRD, HLD, LLD signed off; ADRs 01–06 recorded |
| 0.2 | Monorepo scaffold (section 1 of the LLD), pre-commit (ruff, mypy, eslint, gitleaks) |
| 0.3 | GitHub repo, branch protection, CODEOWNERS, PR template |
| 0.4 | Skeleton `ci.yml` (lint + unit) |
| 0.5 | Sandbox accounts: LLM API, CRM dev, Google/MS test tenant, search API |
| 0.6 | Cloud accounts/subscriptions/projects for AWS, Azure, GCP (dev) |
| 0.7 | Eval dataset v0: 100 labelled inquiry emails, 30 KB docs |

**Exit gate:** Documents approved · CI green on scaffold · all sandbox credentials stored in a secrets vault.

---

## Phase 1: Core Platform & Data (Weeks 3–5)

**Goal:** Backend foundation, data model, auth, and the basic UI shell.

| # | Deliverable | Ref |
|---|---|---|
| 1.1 | FastAPI app: config, DI, health endpoints, Problem Details errors | LLD §3 |
| 1.2 | PostgreSQL schema + Alembic migrations (all core tables, RLS) | LLD §2.2 |
| 1.3 | Redis integration: streams, locks, pub/sub | LLD §2.3 |
| 1.4 | OIDC login, JWT, RBAC roles | HLD §7.1 |
| 1.5 | Workflow CRUD + lifecycle endpoints; WebSocket hub | LLD §3.1 |
| 1.6 | Audit log service with hash chain | LLD §2.2 |
| 1.7 | OpenTelemetry instrumentation baseline | HLD §12 |
| 1.8 | Control Center shell: auth, layout, Workflows list/detail (static) | PRD §4.6 |
| 1.9 | Docker Compose v1 (postgres, redis, api, web) | LLD §11.2 |

**Exit gate:** `docker compose up` gives a login-able UI · API tests ≥ 80% coverage · RLS tenant isolation test passes.

---

## Phase 2: Tools, MCP & Agent Runtime (Weeks 6–8)

**Goal:** The agent infrastructure: durable runtime, tool gateway, MCP servers.

| # | Deliverable | Ref |
|---|---|---|
| 2.1 | Agent worker: Redis Streams consumer, workflow lock, LangGraph `PostgresSaver` | LLD §8 |
| 2.2 | `@agent_node` wrapper: tracing, budget, step recording, retry | LLD §4.3 |
| 2.3 | A2A envelopes + `agent_messages` persistence | HLD §4.3 |
| 2.4 | Tool Gateway: permissions, schema validation, idempotency, audit | LLD §5.1 |
| 2.5 | Policy engine (YAML rules) + unit tests for RULE-01 to RULE-08 | LLD §5.2 |
| 2.6 | Agent identity JWT minting + MCP-side verification | LLD §5.4 |
| 2.7 | MCP servers: `mcp-email`, `mcp-crm`, `mcp-knowledge` with **mock** adapters | LLD §6 |
| 2.8 | Scheduler service (durable timers) | LLD §8 |
| 2.9 | Chaos test: kill worker mid-step → resumes, no duplicate side effects | LLD §15 |

**Exit gate:** A demo graph with 3 tool calls survives a worker kill · an unpermitted tool call is blocked and audited · policy test suite is green.

---

## Phase 3: MVP Sales Workflow + Human-in-the-Loop (Weeks 9–11) → **Release R1**

**Goal:** The reference workflow works end to end with the core agents and approvals.

| # | Deliverable | Ref |
|---|---|---|
| 3.1 | Supervisor: planner, router, re-planner, workflow template | LLD §4.4 |
| 3.2 | Email Agent: understand (classification/entities), draft, send | PRD §4.2 |
| 3.3 | Knowledge Agent: ingestion pipeline + agentic RAG (hybrid + rerank + grounding check) | LLD §7.2, §7.4 |
| 3.4 | CRM Agent: search/dedupe, history, upsert, log activity | PRD §4.2 |
| 3.5 | Lead qualification (rules + LLM) | LLD §4.5 |
| 3.6 | Guardrails: injection detection, citation coverage, commercial flags | LLD §9 |
| 3.7 | HITL: `interrupt()` gates, approval API, SLA escalation | LLD §3.3 |
| 3.8 | Control Center: Approvals Inbox + Approval Card, Workflow plan graph & timeline, KB upload | LLD §10 |
| 3.9 | Working memory (Redis hot state + checkpoints) | HLD §5 |
| 3.10 | Agent eval suite in CI (intent, groundedness) | PRD §6 |
| 3.11 | Real adapters: Gmail/Graph email + HubSpot (or chosen CRM) | — |

**Demo:** Email arrives → understood → KB-grounded draft → approval in UI → sent → CRM updated.

**Exit gate (R1):** Intent accuracy ≥ 90% on eval set · groundedness ≥ 95% · 0 unapproved sends in RULE-01/02 tests · p95 inquiry→draft < 5 min.

---

## Phase 4: Full Agent Team & Memory (Weeks 12–14) → **Release R2**

**Goal:** All specialist agents running; memory across workflows.

| # | Deliverable | Ref |
|---|---|---|
| 4.1 | Research Agent (`mcp-research`: search, fetch, enrich; caching; citations) | PRD §4.2 |
| 4.2 | Calendar Agent (`mcp-calendar`: freebusy, slot proposal, event creation) | PRD §4.2 |
| 4.3 | Follow-Up Agent (`mcp-tasks`, cadences, reply/opt-out detection) | PRD §4.2 |
| 4.4 | Document Agent (`mcp-docs`: research brief, proposal one-pager, reports) | PRD §4.2 |
| 4.5 | Parallel fan-out (research ‖ knowledge ‖ CRM) + join | LLD §4.2 |
| 4.6 | Long-running loop: wait for reply/timer → continue until completion | LLD §4.2 |
| 4.7 | Episodic memory + similar-case retrieval in the planner | LLD §7 |
| 4.8 | Long-term memory: consolidation, conflict resolution, DSAR delete | LLD §7.3 |
| 4.9 | Control Center: Customer 360 / Memory, Agents & Permissions matrix, Integrations, Audit, Reports, Dashboard KPIs | PRD §4.6 |
| 4.10 | Autonomy levels L0 to L3 per workflow | PRD §4.5 |
| 4.11 | Red-team prompt-injection suite in CI | PRD §6 |

**Demo:** A full 13-step workflow including meeting booking, follow-up cadence, and memory recall on a second inquiry from the same customer.

**Exit gate (R2):** All 13 workflow steps pass E2E · repeat-customer test shows memory recall · qualification agreement ≥ 80% · red-team suite 100% blocked.

---

## Phase 5: Containers & AWS Deployment (Weeks 15–17)

**Goal:** Production-grade containers; the first cloud provisioned with Terraform; CI/CD to AWS dev.

| # | Deliverable | Ref |
|---|---|---|
| 5.1 | Multi-stage Dockerfiles for all services; non-root, read-only FS, healthchecks | LLD §11 |
| 5.2 | Compose v2 with all services + secrets + env management | LLD §11.2 |
| 5.3 | `build.yml`: buildx, Trivy, SBOM, Cosign, push to ECR | LLD §13.1 |
| 5.4 | Terraform bootstrap (S3 + DynamoDB state) | LLD §12.3 |
| 5.5 | AWS modules: network, registry, database (RDS+pgvector), cache, storage, secrets, iam, compute (ECS Fargate), lb (ALB+WAF), monitoring | LLD §12.1 |
| 5.6 | `ci.yml` adds terraform fmt/validate/tflint/checkov | LLD §13.1 |
| 5.7 | `deploy.yml` (plan → apply → deploy → health → smoke) for AWS dev via GitHub OIDC | LLD §13.2 |
| 5.8 | CloudWatch dashboards and alerts from the OTel pipeline | LLD §16 |

**Exit gate:** Merge to `main` deploys to AWS dev automatically · smoke tests pass · no long-lived cloud keys in GitHub · image scan has 0 HIGH/CRITICAL findings.

---

## Phase 6: Azure + GCP & Environment Pipelines (Weeks 18–20) → **Release R3**

**Goal:** One architecture, three clouds; dev, staging, and prod promotion with rollback.

| # | Deliverable | Ref |
|---|---|---|
| 6.1 | Azure modules (same interface): VNet, Container Apps, PostgreSQL Flexible, Cache for Redis, Blob, Key Vault, App Gateway+WAF, Managed Identity, Azure Monitor, ACR | HLD §9.1 |
| 6.2 | GCP modules: VPC, Cloud Run, Cloud SQL, Memorystore, GCS, Secret Manager, HTTPS LB + Cloud Armor, Service Accounts / WIF, Cloud Monitoring, Artifact Registry | HLD §9.1 |
| 6.3 | Remote state for Azure (Storage) and GCP (GCS) | LLD §12.3 |
| 6.4 | Per-env tfvars & backends for dev/staging/prod × 3 clouds | LLD §1 |
| 6.5 | Promotion pipeline: dev → staging (auto) → prod (required reviewers), same digest | LLD §13.3 |
| 6.6 | `rollback.yml` + automatic rollback on smoke failure; runtime revision rollback | LLD §13.2 |
| 6.7 | Cross-cloud conformance test suite (same smoke + E2E on all three) | — |
| 6.8 | Cloud comparison doc: cost, limits, and differences per service | — |

**Exit gate (R3):** The same image digest is running and passing smoke tests on AWS, Azure, and GCP · prod deploy is blocked without approval · rollback is demonstrated in < 10 min on each cloud.

---

## Phase 7: Autonomous Deployment Agent & Safety (Weeks 21–22) → **Release R4**

**Goal:** Controlled autonomous deployment.

| # | Deliverable | Ref |
|---|---|---|
| 7.1 | `mcp-devops`: GitHub runs/logs, Terraform plan reader, health checks, allow-listed dispatch | LLD §14.4 |
| 7.2 | Deployment Agent graph: request analysis, config inspection, plan review, CI check | LLD §14.1 |
| 7.3 | Deterministic plan risk rules + LLM summary; `blocked` gate in pipeline | LLD §14.2 |
| 7.4 | Failure RCA: log extraction, signature matching, runbook RAG, remediation | LLD §14.3 |
| 7.5 | Safe retry (≤ 2, non-prod auto, prod with approval) | LLD §14.4 |
| 7.6 | Deployment reports (PR comment + stored artifact) | HLD §11.1 |
| 7.7 | Control Center Deployments screen: analyses, approvals, rollback button | PRD §4.6 |
| 7.8 | Safety verification: RBAC tests, env isolation tests (dev agent cannot touch prod), audit completeness | HLD §11.2 |

**Demo:** A PR introduces a breaking config change → the plan is flagged → the deploy fails in staging → the agent posts an RCA with a fix → retry/rollback requires approval → a report is generated.

**Exit gate (R4):** Agent RCA correct on ≥ 80% of a 20-case seeded failure set · destructive plan is blocked · 100% of agent actions audited · agent has no direct cloud write permission.

---

## Phase 8: Hardening, Pilot & Launch (Weeks 23–24) → **GA**

| # | Deliverable |
|---|---|
| 8.1 | Load test: 1,000 concurrent workflows (mock LLM); tune autoscaling |
| 8.2 | Security review: threat model (STRIDE), pen-test findings fixed, OWASP ASVS L2 checklist |
| 8.3 | Privacy: retention jobs, DSAR export/delete, PII redaction verification |
| 8.4 | DR test: DB restore (RPO ≤ 5 min, RTO ≤ 1 h) |
| 8.5 | Runbooks, on-call, SLOs and error budgets |
| 8.6 | LLM cost controls: per-workflow budgets, model tiering, caching review |
| 8.7 | Pilot with 1 sales team (L1 autonomy → L2 after 2 weeks if edit rate ≤ 20%) |
| 8.8 | User guide, admin guide, training session |

**Exit gate (GA):** BRD success criteria (§12) met for the pilot period · no open critical or high security findings · sign-off from Sponsor, Security, and Engineering.

---

## 2. Team & Roles (suggested)

| Role | FTE | Phases |
|---|---|---|
| Tech Lead / Architect | 1 | All |
| Backend / Agent Engineers | 2–3 | P1–P4, P7 |
| Frontend Engineer | 1 | P1, P3, P4, P7 |
| Platform / DevOps Engineer | 1–2 | P0, P5–P8 |
| ML / Eval Engineer | 1 (0.5) | P3, P4, P7 |
| Product Manager | 1 | All |
| QA / Security (shared) | 0.5 | P3–P8 |

## 3. Requirements Traceability (summary)

| BR | Phase(s) |
|---|---|
| BR-01, 03, 04, 05, 06, 07, 08 | P3 |
| BR-02, 09, 10, 11, 16, 21 | P4 |
| BR-12, 13, 14 | P2 (foundation), P3–P4 |
| BR-15 | P1, P3 |
| BR-17 | P5, P6 |
| BR-18, 20 | P5, P6 |
| BR-19 | P7 |

## 4. Phase-Level Risks

| Phase | Risk | Mitigation |
|---|---|---|
| P3 | Real email/CRM OAuth setup delays | Mock adapters first; real adapters behind feature flag |
| P4 | Memory quality (wrong facts stored) | Confidence threshold, provenance, admin review UI |
| P5–P6 | Cloud service differences break the common module interface | Interface defined in P5 with Azure/GCP review; per-cloud adapters inside modules |
| P6 | pgvector availability/version differences across managed Postgres | Verify extension support in P0 spike |
| P7 | Agent over-reach in CI | Server-side allow-list, read-only roles, approval on prod |
| P8 | Pilot user trust | Start at L1 autonomy, transparent reasoning, fast override |

## 5. Definition of Done (every phase)

- Code reviewed and merged; CI green (lint, tests, security, evals).
- Docs updated (API/OpenAPI, ADRs, runbooks).
- Telemetry and alerts in place for new components.
- Demo recorded; exit gate checklist signed by the Tech Lead and PM.
