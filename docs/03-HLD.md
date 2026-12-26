# High-Level Design (HLD)

## Autonomous Business Operations Agent (ABOA)

| Field | Value |
|---|---|
| Document ID | ABOA-HLD-001 |
| Version | 1.0 |
| Status | Draft for Review |
| Date | 2026-12-26 |
| Traces To | ABOA-BRD-001, ABOA-PRD-001 |

---

## 1. Architecture Principles

1. **One architecture, three clouds.** Cloud-agnostic app layer; cloud specifics only in Terraform modules and thin adapters.
2. **Agents propose, policy disposes.** Every side-effecting tool call passes through a Policy & Approval gateway.
3. **Durable by default.** All workflow state is checkpointed; every step is resumable and idempotent.
4. **Least privilege.** Each agent has its own identity and an explicit tool allow-list.
5. **Grounded outputs.** Customer-facing content must cite retrieved knowledge.
6. **Observable everything.** Traces span UI → API → Supervisor → Agent → MCP tool → external API.
7. **Stateless compute, stateful stores.** API, workers, and MCP servers scale horizontally.

## 2. System Context (C4 Level 1)

```mermaid
flowchart LR
    Rep[Sales Rep / Manager] -->|Approve, monitor| ABOA
    Admin[Ops Admin] -->|Configure| ABOA
    Eng[Platform Engineer] -->|Deploy, operate| ABOA
    Prospect[Prospect / Customer] <-->|Email, invites| Mail

    subgraph ABOA[ABOA Platform]
    end

    ABOA <--> Mail[Email: Gmail / MS Graph]
    ABOA <--> CRM[CRM: HubSpot / Salesforce]
    ABOA <--> Cal[Calendar: Google / Outlook]
    ABOA <--> Web[Web Search & Enrichment APIs]
    ABOA <--> LLM[LLM Provider: Claude]
    ABOA <--> Chat[Slack / Teams notifications]
    ABOA <--> GH[GitHub Actions]
    GH --> Clouds[AWS / Azure / GCP]
```

## 3. Container Architecture (C4 Level 2)

```mermaid
flowchart TB
    subgraph Client
        UI[Operations Control Center<br/>React + TypeScript]
    end

    subgraph Edge
        LB[Load Balancer / API Gateway<br/>TLS, WAF]
    end

    subgraph App[Application Tier - containers]
        API[ABOA API<br/>FastAPI]
        WS[Realtime Gateway<br/>WebSocket/SSE in API]
        ORCH[Agent Runtime Workers<br/>LangGraph Supervisor + Agents]
        SCHED[Scheduler / Timer Worker]
        INGEST[Ingestion Worker<br/>email webhooks, doc indexing]
        POL[Policy & Approval Service]
        MEM[Memory Service]
    end

    subgraph MCP[MCP Tool Servers]
        M1[mcp-email]
        M2[mcp-crm]
        M3[mcp-calendar]
        M4[mcp-research]
        M5[mcp-knowledge]
        M6[mcp-docs]
        M7[mcp-tasks]
        M8[mcp-devops]
    end

    subgraph Data
        PG[(PostgreSQL<br/>+ pgvector)]
        RD[(Redis<br/>cache, streams, locks)]
        OBJ[(Object Storage<br/>docs, reports, artifacts)]
        SEC[(Secrets Manager)]
    end

    subgraph Obs[Observability]
        OTEL[OpenTelemetry Collector]
        MON[Cloud Monitoring + Logs]
    end

    UI --> LB --> API
    API <--> WS
    API --> RD
    API --> PG
    API --> POL
    RD -->|task streams| ORCH
    ORCH --> MEM
    ORCH --> POL
    ORCH -->|MCP over HTTP| MCP
    SCHED --> RD
    INGEST --> RD
    INGEST --> PG
    MEM --> PG
    MEM --> RD
    MCP --> SEC
    MCP --> OBJ
    App --> OTEL --> MON
```

### 3.1 Container Responsibilities

| Container | Responsibility | Scaling |
|---|---|---|
| **Control Center (web)** | SPA for dashboards, approvals, config, audit, deployments | CDN/static or container |
| **ABOA API** | REST + WebSocket; auth (OIDC/JWT), RBAC, workflow CRUD, approval endpoints, webhooks | HPA on CPU/RPS |
| **Agent Runtime Workers** | Run LangGraph graphs (Supervisor + specialist agents); consume tasks from Redis Streams | Autoscale on stream lag |
| **Scheduler** | Durable timers (follow-ups, SLA escalations, cadence steps) | 1–2 replicas with leader lock |
| **Ingestion Worker** | Email push/poll ingestion; knowledge document chunking + embeddings | Autoscale on queue |
| **Policy & Approval Service** | Evaluates tool-call policies; creates approval requests; records decisions | Library + API module |
| **Memory Service** | Unified API over working/semantic/episodic/long-term memory | Library + API module |
| **MCP Servers** | Each wraps one integration domain and exposes tools via MCP; holds the integration credentials | Independent scaling |
| **PostgreSQL + pgvector** | System of record, LangGraph checkpoints, audit, memory, vectors | Managed HA |
| **Redis** | Working memory cache, task streams, distributed locks, rate limiting, pub/sub to UI | Managed HA |
| **Object Storage** | Uploaded docs, generated documents, reports, deployment reports | Managed |

## 4. Multi-Agent Architecture

### 4.1 Topology

A **hierarchical supervisor** pattern built in LangGraph. The Supervisor owns the plan and the workflow state. Specialist agents are subgraphs with their own prompts, tools, and identity.

```mermaid
flowchart TB
    EVT[Trigger Event<br/>email / schedule / API / UI] --> SUP

    SUP{{Business Operations Supervisor<br/>plan, delegate, re-plan, gate}}

    SUP <-->|A2A| EA[Email Agent]
    SUP <-->|A2A| RA[Research Agent]
    SUP <-->|A2A| CA[CRM Agent]
    SUP <-->|A2A| KA[Knowledge Agent]
    SUP <-->|A2A| CLA[Calendar Agent]
    SUP <-->|A2A| DA[Document Agent]
    SUP <-->|A2A| FA[Follow-Up Agent]

    SUP --> HITL[[Human Approval Gate]]
    HITL --> SUP

    EA & RA & CA & KA & CLA & DA & FA --> GW[Tool Gateway<br/>authz + policy + audit]
    GW --> MCPS[MCP Servers]
```

### 4.2 Agent Catalogue

| Agent | Identity (service principal) | Model tier | Key tools | Side effects |
|---|---|---|---|---|
| Supervisor | `agent:supervisor` | Large | `plan.*`, `score.lead`, `memory.*` | None directly |
| Email | `agent:email` | Small (classify) / Large (draft) | `email.get`, `email.draft`, `email.send` | Send email |
| Research | `agent:research` | Medium | `web.search`, `web.fetch`, `enrich.company` | None |
| CRM | `agent:crm` | Small | `crm.search`, `crm.get`, `crm.upsert`, `crm.log_activity` | Write CRM |
| Knowledge | `agent:knowledge` | Medium | `kb.search`, `kb.get_chunk` | None |
| Calendar | `agent:calendar` | Small | `cal.freebusy`, `cal.create_event`, `cal.update_event` | Create event |
| Document | `agent:document` | Large | `doc.render`, `doc.store` | Store file |
| Follow-Up | `agent:followup` | Small | `task.create`, `task.update`, `timer.schedule` | Create tasks/timers |
| Deployment | `agent:deploy` | Large | `gh.*`, `tf.show_plan`, `health.check`, `logs.query` | Dispatch allow-listed workflows |

### 4.3 Agent-to-Agent (A2A) Communication

- Agents communicate through **typed message envelopes** (`AgentTask`, `AgentResult`, `AgentQuery`) stored in the workflow state and in the `agent_messages` table. This gives replay and audit.
- In-process delegation uses LangGraph subgraph invocation. Cross-process or remote agents use the **A2A protocol** (JSON-RPC over HTTP with Agent Cards), so agents can be deployed independently later.
- Every message carries `workflow_id`, `correlation_id`, `sender`, `recipient`, `intent`, `payload`, `trace_context`.

### 4.4 Agentic RAG

```mermaid
flowchart LR
    Q[Agent question] --> RW[Query rewrite / decomposition]
    RW --> R1[Hybrid retrieval<br/>vector + BM25]
    R1 --> RR[Re-rank]
    RR --> G{Sufficient &<br/>relevant?}
    G -- No --> RW
    G -- Yes --> ANS[Grounded answer + citations]
    ANS --> V[Groundedness self-check]
    V -- fail --> RW
```
- Max 3 retrieval iterations. Below the confidence threshold the agent returns "insufficient knowledge" and does not guess.

## 5. Memory Architecture

| Layer | Purpose | Storage | Lifetime | Access pattern |
|---|---|---|---|---|
| **Working** | Plan, step state, scratchpad, intermediate artifacts | LangGraph checkpointer (Postgres) + Redis hot cache | Workflow lifetime (+7 d) | Key lookup by `workflow_id` |
| **Semantic** | Product docs, policies, company facts, playbooks | `kb_chunks` (pgvector) + object storage | Until doc removed | Hybrid search |
| **Episodic** | "What happened": actions, decisions, outcomes, approvals, feedback | `episodes` (+ embedding) | Retention policy | Similar-case retrieval, analytics |
| **Long-Term** | Customer/org facts: preferences, relationships, history summaries | `memory_facts` (+ embedding), versioned | Retention policy, DSAR-deletable | By entity + semantic |

**Memory write path:** At workflow end (and at key milestones) the Supervisor runs a *memory consolidation* step. It extracts candidate facts, de-duplicates them against existing facts, resolves conflicts (newer + higher confidence wins, old version kept), and writes with provenance.

## 6. Durable Workflow & Failure Recovery

| Concern | Mechanism |
|---|---|
| State persistence | LangGraph `PostgresSaver` checkpoint after every node |
| Work distribution | Redis Streams consumer groups; at-least-once delivery |
| Exactly-once side effects | Idempotency key per tool call (`workflow_id:step_id:attempt-agnostic hash`); MCP servers dedupe via `tool_invocations` table |
| Crash recovery | Pending-entries reclaim (`XAUTOCLAIM`) after visibility timeout → resume from last checkpoint |
| Long waits (approvals, follow-ups, replies) | Graph `interrupt()`; Scheduler/webhook re-enqueues on event or timer |
| Transient failures | Exponential backoff with jitter; per-integration circuit breaker |
| Permanent failures | Step marked `FAILED` → Supervisor re-plans (alternate path) or escalates to human; dead-letter stream |
| Budget overrun | Hard stop → `NEEDS_ATTENTION` status |

### 6.1 Workflow State Machine

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> RUNNING
    RUNNING --> WAITING_APPROVAL
    WAITING_APPROVAL --> RUNNING: approved / edited
    WAITING_APPROVAL --> CANCELLED: rejected (terminal)
    RUNNING --> WAITING_EVENT: awaiting reply / timer
    WAITING_EVENT --> RUNNING: event / timer fired
    RUNNING --> RETRYING
    RETRYING --> RUNNING
    RETRYING --> NEEDS_ATTENTION
    RUNNING --> PAUSED
    PAUSED --> RUNNING
    NEEDS_ATTENTION --> RUNNING: operator resumes
    RUNNING --> COMPLETED
    RUNNING --> FAILED
    COMPLETED --> [*]
    FAILED --> [*]
    CANCELLED --> [*]
```

## 7. Security Architecture

### 7.1 Identity & Access

| Principal | Authn | Authz |
|---|---|---|
| Human users | OIDC SSO (Entra ID / Google / Okta) → JWT | RBAC roles: `viewer`, `rep`, `approver`, `admin`, `platform_engineer`, `security_auditor` |
| Agents | Signed agent identity (service JWT minted by API, short TTL, `sub=agent:<name>`) | Tool permission matrix + policy engine |
| MCP servers | mTLS / signed service tokens within the private network | Validate agent JWT + scopes per tool |
| CI/CD | GitHub OIDC → cloud federated identity (no long-lived keys) | Environment-scoped roles |

### 7.2 Tool Gateway (every tool call)

```
Agent → Tool Gateway:
   1. Authenticate agent identity
   2. Check tool in agent allow-list (permission matrix)
   3. Validate args against JSON schema
   4. Evaluate policy (risk, autonomy level, business rules)
        → ALLOW | DENY | REQUIRE_APPROVAL
   5. Attach idempotency key
   6. Invoke MCP tool
   7. Write audit record (redacted)
```

### 7.3 Prompt-Injection Defence

- Untrusted content (emails, web pages) is wrapped and labelled as *data* and is never concatenated into system instructions.
- Tool calls are decided by the planner with policy checks. Instructions found inside untrusted content cannot widen permissions.
- Output guardrails: PII leak check, competitor/pricing claims check, link allow-list.
- A red-team test suite runs in CI.

### 7.4 Data Protection

TLS everywhere. Encryption at rest is cloud-managed (with a CMK option). PII is redacted in logs and traces. Row-level tenant isolation uses `tenant_id` with Postgres RLS. Secrets live only in AWS Secrets Manager / Azure Key Vault / GCP Secret Manager and are injected at runtime.

## 8. Integration Architecture (MCP)

- Each integration domain is a **separate MCP server** using Streamable HTTP transport. Each one holds only its own credentials.
- Each MCP server has **provider adapters** behind it (for example, `mcp-crm` → HubSpot adapter | Salesforce adapter | Mock adapter).
- OAuth tokens for user-delegated access (mail/calendar) are stored encrypted. Refresh is handled by the MCP server.
- Inbound events (new email, calendar response, CRM webhook) → API webhook endpoint → Redis Stream → Supervisor.

## 9. Multi-Cloud Deployment Architecture

### 9.1 Service Mapping: One Architecture, Three Implementations

| Capability | AWS | Azure | GCP |
|---|---|---|---|
| Network | VPC, public/private subnets, NAT GW | VNet, subnets, NAT Gateway | VPC, subnets, Cloud NAT |
| Container runtime | ECS Fargate (EKS optional) | Azure Container Apps (AKS optional) | Cloud Run (GKE optional) |
| PostgreSQL | RDS for PostgreSQL (Multi-AZ) + pgvector | Azure Database for PostgreSQL Flexible Server + pgvector | Cloud SQL for PostgreSQL (HA) + pgvector |
| Redis | ElastiCache for Redis | Azure Cache for Redis | Memorystore for Redis |
| Object storage | S3 | Blob Storage | Cloud Storage |
| Load balancing | ALB (+ WAF) | Application Gateway (+ WAF) | External HTTPS Load Balancer (+ Cloud Armor) |
| IAM | IAM roles, task roles, OIDC provider | Managed Identities, RBAC, federated credentials | Service Accounts, Workload Identity Federation |
| Secrets | Secrets Manager | Key Vault | Secret Manager |
| Monitoring | CloudWatch + X-Ray (via OTel) | Azure Monitor + App Insights | Cloud Monitoring + Cloud Trace |
| Registry | ECR | ACR | Artifact Registry |
| TF remote state | S3 + DynamoDB lock | Azure Storage container (blob lease) | GCS bucket (native lock) |

### 9.2 Reference Deployment Topology (per cloud)

```mermaid
flowchart TB
    Internet --> WAF[WAF + Load Balancer]
    subgraph VPC[Private Network]
        subgraph Public[Public subnet]
            WAF
            NAT[NAT]
        end
        subgraph PrivApp[Private app subnet]
            WEB[web]
            API[api]
            WRK[agent-worker xN]
            SCH[scheduler]
            ING[ingestion]
            MCPS[mcp-* servers]
        end
        subgraph PrivData[Private data subnet]
            PG[(PostgreSQL HA)]
            RD[(Redis)]
        end
    end
    WAF --> WEB & API
    API & WRK & SCH & ING & MCPS --> PG & RD
    MCPS --> NAT --> Ext[External APIs]
    WRK --> NAT --> LLM[LLM API]
    PrivApp --> OBJ[(Object Storage)]
    PrivApp --> SM[(Secrets Manager)]
```

### 9.3 Environments

| Env | Purpose | Deploy trigger | Approval | Sizing |
|---|---|---|---|---|
| dev | Integration | Merge to `main` | None | Minimal, scale-to-zero |
| staging | Pre-prod, prod-like | After dev smoke passes | None (auto) | Prod-like, smaller |
| prod | Live | Release tag / promotion | **Required** (GitHub Environment reviewers) | HA, Multi-AZ |

Each environment uses a separate cloud account/subscription/project (or at minimum a separate state and resource group), which gives environment isolation.

## 10. CI/CD Architecture

```mermaid
flowchart LR
    P[Developer push / PR] --> CI[CI: lint, unit, integration,<br/>agent evals, SAST, deps scan]
    CI --> B[Docker build multi-stage]
    B --> S[Image scan + SBOM + sign]
    S --> R[Push to Registry<br/>ECR/ACR/AR]
    R --> TP[Terraform fmt/validate/plan]
    TP --> DA1[[Deployment Agent:<br/>plan analysis]]
    DA1 --> TA[Terraform apply]
    TA --> D[Deploy app<br/>new revision]
    D --> H[Health checks]
    H --> SM[Smoke tests]
    SM --> MON[Monitoring / alerts]
    SM -- fail --> RB[Auto rollback]
    H -- fail --> DA2[[Deployment Agent:<br/>log RCA + remediation]]
```

Promotion: `dev → staging → prod`, using the same immutable image digest throughout.

## 11. Autonomous Deployment Agent

### 11.1 Capabilities

| Capability | Inputs | Output |
|---|---|---|
| Analyse deployment request | PR/release metadata, changed files | Risk classification (low/med/high) |
| Inspect configuration | Env vars (names only), Helm/Compose/TF vars | Misconfiguration findings |
| Analyse Terraform plan | `terraform show -json` | Summary, destroy/replace flags, security diffs, cost hints |
| Check CI results | GitHub Actions run/jobs API | Pass/fail summary |
| Read logs / detect failures | Job logs, cloud logs | Failure signature |
| Root cause + remediation | Logs + diff + runbooks (RAG) | RCA report + recommended fix |
| Safe retry | Allow-listed workflow dispatch | Retry of transient failures (max 2) |
| Health/smoke validation | Health endpoints, smoke workflow | Pass/fail |
| Deployment report | All of the above | Markdown/PDF report stored + posted to PR |

### 11.2 Safety Controls

| Control | Implementation |
|---|---|
| Limited tool permissions | Read-only GitHub/cloud scopes; write only to `workflow_dispatch` for allow-listed workflows |
| RBAC | Agent requests are tied to the requesting human's role; prod actions need `deploy:prod:approve` |
| Human approval | GitHub Environment protection + ABOA approval card for prod / destructive plans |
| Environment isolation | Separate cloud accounts/projects and OIDC roles per env; agent prod role cannot apply |
| Audit logs | Every agent action → `audit_log` + GitHub PR comment |
| Rollback | Pre-defined rollback workflow (previous digest); agent may *recommend*; prod execution needs approval |
| Blast-radius guard | Plans with `delete` of stateful resources (DB, buckets) blocked unless explicit override approval |

## 12. Observability

- **Tracing:** OpenTelemetry SDK in API, workers, MCP servers. Spans for each agent node, LLM call (model, tokens, cost), and tool call.
- **Metrics:** workflow throughput, step latency, failure rate, approval wait time, token usage, cost, queue lag.
- **Logs:** JSON structured logs with `trace_id`, `workflow_id`, `agent`. PII redacted.
- **Dashboards & alerts:** SLO burn alerts (availability, latency), stuck workflows, DLQ growth, LLM error rate.

## 13. Technology Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite, TanStack Query, Tailwind + shadcn/ui, React Flow (plan graph) |
| Backend API | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic |
| Agents | LangGraph, LangChain core, Anthropic Claude models (tiered) |
| Tools | MCP Python SDK (FastMCP), Streamable HTTP |
| Data | PostgreSQL 16 + pgvector, Redis 7 |
| Queue | Redis Streams |
| Auth | OIDC (Authlib), JWT |
| Observability | OpenTelemetry, Prometheus format metrics, LangSmith/Langfuse (optional) |
| IaC | Terraform ≥ 1.7 |
| CI/CD | GitHub Actions, Trivy, Semgrep/Bandit, Syft, Cosign |
| Containers | Docker multi-stage, distroless/slim images |

## 14. Key Architecture Decisions (ADR Summary)

| ADR | Decision | Rationale |
|---|---|---|
| ADR-01 | LangGraph hierarchical supervisor | Explicit state graphs, checkpoints, interrupts for HITL |
| ADR-02 | pgvector over a separate vector DB for v1 | Fewer moving parts and transactional consistency with memory metadata; can migrate to Qdrant later behind `VectorStore` interface |
| ADR-03 | Redis Streams over Kafka/SQS | Cloud-portable, already required for cache; adequate throughput |
| ADR-04 | MCP servers per integration domain | Credential isolation, independent scaling, reusable by other agents |
| ADR-05 | Serverless containers (Fargate / Container Apps / Cloud Run) as default runtime | Lower ops burden; consistent container contract; K8s optional |
| ADR-06 | Deployment Agent operates via GitHub APIs, not direct cloud write access | Keeps all changes in the audited pipeline |
