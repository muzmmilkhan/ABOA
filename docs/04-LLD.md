# Low-Level Design (LLD)

## Autonomous Business Operations Agent (ABOA)

| Field | Value |
|---|---|
| Document ID | ABOA-LLD-001 |
| Version | 1.0 |
| Status | Draft for Review |
| Date | 2026-12-26 |
| Traces To | ABOA-HLD-001, ABOA-PRD-001 |

---

## 1. Repository Structure (Monorepo)

```
aboa/
├── apps/
│   ├── api/                       # FastAPI service
│   │   ├── aboa_api/
│   │   │   ├── main.py
│   │   │   ├── config.py          # pydantic-settings
│   │   │   ├── deps.py            # DI: db session, current_user, rbac
│   │   │   ├── auth/              # oidc.py, jwt.py, rbac.py, agent_identity.py
│   │   │   ├── routers/           # workflows, approvals, customers, kb, agents,
│   │   │   │                      # integrations, audit, reports, deployments, webhooks, health
│   │   │   ├── schemas/           # Pydantic request/response models
│   │   │   ├── services/          # workflow_service, approval_service, ...
│   │   │   └── realtime/          # websocket hub (Redis pub/sub)
│   │   └── tests/
│   ├── worker/                    # Agent runtime (LangGraph)
│   │   ├── aboa_agents/
│   │   │   ├── runtime/           # consumer.py, checkpointer.py, budget.py
│   │   │   ├── graphs/            # sales_inquiry.py, deployment.py
│   │   │   ├── supervisor/        # planner.py, router.py, replanner.py
│   │   │   ├── agents/            # email.py, research.py, crm.py, knowledge.py,
│   │   │   │                      # calendar.py, document.py, followup.py, deploy.py
│   │   │   ├── a2a/               # envelopes.py, bus.py
│   │   │   ├── tools/             # gateway.py, mcp_client.py
│   │   │   ├── memory/            # working.py, semantic.py, episodic.py, longterm.py, consolidate.py
│   │   │   ├── rag/               # retriever.py, reranker.py, grounding.py
│   │   │   ├── guardrails/        # injection.py, output_checks.py
│   │   │   └── prompts/           # *.md versioned prompts
│   │   └── tests/ evals/
│   ├── scheduler/                 # durable timers
│   ├── ingestion/                 # email ingestion, document indexing
│   └── web/                       # React Control Center
├── mcp-servers/
│   ├── mcp-email/  mcp-crm/  mcp-calendar/  mcp-research/
│   ├── mcp-knowledge/  mcp-docs/  mcp-tasks/  mcp-devops/
├── packages/
│   ├── aboa_common/               # shared models, db, telemetry, policy engine
│   └── aboa_policy/               # policy rules (YAML) + evaluator
├── infra/
│   ├── modules/
│   │   ├── aws/   {network,compute,database,cache,storage,secrets,lb,iam,monitoring,registry}
│   │   ├── azure/ {same interface}
│   │   └── gcp/   {same interface}
│   ├── stacks/
│   │   ├── aws/   main.tf variables.tf outputs.tf backend.tf
│   │   ├── azure/ ...
│   │   └── gcp/   ...
│   └── envs/      {dev,staging,prod}/{aws,azure,gcp}.tfvars
├── deploy/
│   ├── docker/                    # Dockerfiles
│   └── compose/                   # docker-compose.yml, .env.example
├── .github/workflows/             # ci.yml, build.yml, deploy.yml, rollback.yml, smoke.yml, deploy-agent.yml
└── docs/
```

## 2. Data Model (PostgreSQL)

All tables include `tenant_id UUID NOT NULL`, `created_at`, `updated_at`. Row-Level Security is enforced on `tenant_id = current_setting('app.tenant_id')::uuid`.

### 2.1 ER Overview

```mermaid
erDiagram
    TENANT ||--o{ USER : has
    TENANT ||--o{ WORKFLOW : runs
    WORKFLOW ||--o{ WORKFLOW_STEP : contains
    WORKFLOW ||--o{ AGENT_MESSAGE : exchanges
    WORKFLOW_STEP ||--o{ TOOL_INVOCATION : performs
    TOOL_INVOCATION ||--o| APPROVAL : may_require
    WORKFLOW ||--o{ EPISODE : produces
    CUSTOMER ||--o{ MEMORY_FACT : remembers
    CUSTOMER ||--o{ WORKFLOW : subject_of
    KB_DOCUMENT ||--o{ KB_CHUNK : split_into
    AGENT ||--o{ AGENT_PERMISSION : granted
    AUDIT_LOG }o--|| TENANT : records
    DEPLOYMENT ||--o{ DEPLOYMENT_ANALYSIS : analysed_by
```

### 2.2 DDL (core)

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

-- Identity ---------------------------------------------------------------
CREATE TABLE tenants (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL,
  region TEXT NOT NULL DEFAULT 'eu',
  settings JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  email CITEXT NOT NULL,
  display_name TEXT,
  roles TEXT[] NOT NULL DEFAULT '{viewer}',
  oidc_sub TEXT UNIQUE,
  manager_id UUID REFERENCES users(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, email)
);

CREATE TABLE agents (
  id TEXT PRIMARY KEY,                          -- 'agent:email'
  display_name TEXT NOT NULL,
  model_tier TEXT NOT NULL,                     -- small|medium|large
  prompt_version TEXT NOT NULL,
  enabled BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE agent_permissions (
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  agent_id TEXT NOT NULL REFERENCES agents(id),
  tool_name TEXT NOT NULL,                      -- 'email.send'
  mode TEXT NOT NULL CHECK (mode IN ('allow','approval','deny')),
  constraints JSONB NOT NULL DEFAULT '{}',      -- e.g. {"max_per_hour":50}
  updated_by UUID REFERENCES users(id),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, agent_id, tool_name)
);

-- Customers --------------------------------------------------------------
CREATE TABLE customers (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  kind TEXT NOT NULL CHECK (kind IN ('person','organization')),
  name TEXT NOT NULL,
  primary_email CITEXT,
  domain TEXT,
  crm_ref TEXT,                                 -- external CRM id
  organization_id UUID REFERENCES customers(id),
  opted_out BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ON customers (tenant_id, primary_email);
CREATE INDEX ON customers (tenant_id, domain);

-- Workflows --------------------------------------------------------------
CREATE TYPE workflow_status AS ENUM
 ('PENDING','RUNNING','WAITING_APPROVAL','WAITING_EVENT','RETRYING',
  'PAUSED','NEEDS_ATTENTION','COMPLETED','FAILED','CANCELLED');

CREATE TABLE workflows (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  type TEXT NOT NULL,                           -- 'sales_inquiry'
  status workflow_status NOT NULL DEFAULT 'PENDING',
  autonomy_level SMALLINT NOT NULL DEFAULT 1,   -- L0..L3
  customer_id UUID REFERENCES customers(id),
  owner_user_id UUID REFERENCES users(id),
  trigger JSONB NOT NULL,                       -- {source:'email', message_id:...}
  plan JSONB,                                   -- current plan snapshot
  result JSONB,
  budget JSONB NOT NULL DEFAULT '{"max_steps":60,"max_tokens":400000,"max_minutes":20160}',
  usage JSONB NOT NULL DEFAULT '{"steps":0,"tokens":0,"cost_usd":0}',
  thread_id TEXT NOT NULL UNIQUE,               -- LangGraph thread id
  error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ
);
CREATE INDEX ON workflows (tenant_id, status, updated_at DESC);

CREATE TABLE workflow_steps (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_id UUID NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  tenant_id UUID NOT NULL,
  step_key TEXT NOT NULL,                       -- 'research_company'
  agent_id TEXT NOT NULL REFERENCES agents(id),
  status TEXT NOT NULL,                         -- queued|running|succeeded|failed|skipped|waiting
  attempt SMALLINT NOT NULL DEFAULT 1,
  input JSONB, output JSONB, error TEXT,
  tokens_in INT DEFAULT 0, tokens_out INT DEFAULT 0, cost_usd NUMERIC(10,5) DEFAULT 0,
  started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ,
  UNIQUE (workflow_id, step_key, attempt)
);

CREATE TABLE agent_messages (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_id UUID NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  tenant_id UUID NOT NULL,
  correlation_id UUID NOT NULL,
  sender TEXT NOT NULL, recipient TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('task','result','query','event')),
  intent TEXT NOT NULL,
  payload JSONB NOT NULL,
  trace_id TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE tool_invocations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL,
  workflow_id UUID REFERENCES workflows(id),
  step_id UUID REFERENCES workflow_steps(id),
  agent_id TEXT NOT NULL,
  tool_name TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  args_redacted JSONB NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('ALLOW','DENY','REQUIRE_APPROVAL')),
  status TEXT NOT NULL,                         -- pending|succeeded|failed|blocked
  result_redacted JSONB,
  latency_ms INT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, idempotency_key)
);

-- Approvals --------------------------------------------------------------
CREATE TABLE approvals (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL,
  workflow_id UUID NOT NULL REFERENCES workflows(id),
  tool_invocation_id UUID REFERENCES tool_invocations(id),
  action_type TEXT NOT NULL,                    -- 'email.send', 'deploy.prod'
  risk_reasons TEXT[] NOT NULL,
  proposal JSONB NOT NULL,                      -- draft content / plan summary
  context JSONB NOT NULL,                       -- links to research, crm, citations
  status TEXT NOT NULL DEFAULT 'PENDING'
         CHECK (status IN ('PENDING','APPROVED','EDITED','REJECTED','CHANGES_REQUESTED','EXPIRED','ESCALATED')),
  assignee_user_id UUID REFERENCES users(id),
  required_role TEXT NOT NULL DEFAULT 'approver',
  decided_by UUID REFERENCES users(id),
  decision_payload JSONB,                       -- edited content / reason
  due_at TIMESTAMPTZ NOT NULL,
  decided_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ON approvals (tenant_id, status, due_at);

-- Memory -----------------------------------------------------------------
CREATE TABLE kb_documents (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL,
  title TEXT NOT NULL, source_uri TEXT NOT NULL, mime TEXT,
  version INT NOT NULL DEFAULT 1, checksum TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',       -- pending|indexed|failed
  tags TEXT[] DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE kb_chunks (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL,
  document_id UUID NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
  ordinal INT NOT NULL,
  content TEXT NOT NULL,
  content_tsv TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
  embedding VECTOR(1024) NOT NULL,
  metadata JSONB NOT NULL DEFAULT '{}'          -- headings, page, product
);
CREATE INDEX ON kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON kb_chunks USING gin (content_tsv);

CREATE TABLE episodes (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL,
  workflow_id UUID REFERENCES workflows(id),
  customer_id UUID REFERENCES customers(id),
  summary TEXT NOT NULL,                        -- "Inquiry from X about Y; scored 78; meeting booked"
  actions JSONB NOT NULL,                       -- condensed action list
  outcome TEXT NOT NULL,                        -- meeting_booked|nurture|declined|no_response|...
  feedback JSONB,                               -- approver edits, ratings
  embedding VECTOR(1024),
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ON episodes USING hnsw (embedding vector_cosine_ops);

CREATE TABLE memory_facts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL,
  customer_id UUID NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  category TEXT NOT NULL,                       -- preference|relationship|need|objection|profile
  fact TEXT NOT NULL,
  confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  source JSONB NOT NULL,                        -- {workflow_id, message_id, agent}
  valid_from TIMESTAMPTZ NOT NULL DEFAULT now(),
  valid_to TIMESTAMPTZ,                         -- null = current
  superseded_by UUID REFERENCES memory_facts(id),
  embedding VECTOR(1024)
);
CREATE INDEX ON memory_facts (tenant_id, customer_id) WHERE valid_to IS NULL;

-- Audit (append-only) ----------------------------------------------------
CREATE TABLE audit_log (
  id BIGSERIAL PRIMARY KEY,
  tenant_id UUID NOT NULL,
  actor_type TEXT NOT NULL CHECK (actor_type IN ('user','agent','system')),
  actor_id TEXT NOT NULL,
  action TEXT NOT NULL,
  resource_type TEXT NOT NULL, resource_id TEXT,
  details JSONB NOT NULL,
  approval_id UUID,
  trace_id TEXT,
  prev_hash TEXT, hash TEXT NOT NULL,           -- hash chain for tamper evidence
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
REVOKE UPDATE, DELETE ON audit_log FROM aboa_app;

-- Deployments ------------------------------------------------------------
CREATE TABLE deployments (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  cloud TEXT NOT NULL CHECK (cloud IN ('aws','azure','gcp')),
  environment TEXT NOT NULL CHECK (environment IN ('dev','staging','prod')),
  git_sha TEXT NOT NULL, image_digest TEXT NOT NULL,
  gh_run_id BIGINT, status TEXT NOT NULL,
  requested_by TEXT NOT NULL, approved_by TEXT,
  previous_deployment_id UUID REFERENCES deployments(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), finished_at TIMESTAMPTZ
);

CREATE TABLE deployment_analyses (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  deployment_id UUID NOT NULL REFERENCES deployments(id),
  kind TEXT NOT NULL,                           -- plan_review|failure_rca|validation|report
  risk TEXT,                                    -- low|medium|high|blocked
  summary TEXT NOT NULL,
  findings JSONB NOT NULL,
  recommendations JSONB,
  report_uri TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### 2.3 Redis Key Design

| Key / Stream | Type | Purpose | TTL |
|---|---|---|---|
| `wf:{id}:state` | Hash | Hot copy of working memory (status, current step, plan version) | 7 d after terminal |
| `wf:{id}:lock` | String (SET NX PX) | Single-runner lock per workflow | 60 s, renewed |
| `stream:workflow.tasks` | Stream | Run/resume workflow commands (consumer group `agent-workers`) | MAXLEN ~1M |
| `stream:events.inbound` | Stream | Email/calendar/CRM webhooks | MAXLEN ~1M |
| `stream:dlq` | Stream | Poison messages | 30 d |
| `timers` | Sorted set (score = due epoch) | Durable timers (follow-ups, SLA) | — |
| `timers:data` | Hash (timer id → JSON) | Timer payloads for the sorted set | — |
| `scheduler:leader` | String (SET NX PX) | Scheduler leader lease | 10 s, renewed |
| `idem:{server}:{tenant}:{key}` | String (JSON) | MCP server-side idempotency (stored result) | 30 d |
| `msgfail:{stream}:{msg_id}` | Counter | Failed executions of a stream entry (poison detection) | 1 d |
| `rl:{tenant}:{tool}` | String counter | Rate limiting per tool | window |
| `cache:research:{domain}` | String (JSON) | Company research cache | 7 d |
| `cache:emb:{sha256}` | String | Embedding cache | 30 d |
| `pubsub:tenant:{id}` | Pub/Sub channel | Realtime UI updates | — |

## 3. API Design (FastAPI)

Base path: `/api/v1`. Auth: `Authorization: Bearer <JWT>`. Errors use RFC 7807 Problem Details.

### 3.1 Endpoints

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/health/live`, `/health/ready` | public | Liveness; readiness checks DB, Redis |
| POST | `/workflows` | rep+ | Start workflow `{type, trigger, customer_id?, autonomy_level?}` |
| GET | `/workflows` | viewer+ | List with filters `status,type,owner,from,to`, cursor pagination |
| GET | `/workflows/{id}` | viewer+ | Detail: plan, steps, usage |
| GET | `/workflows/{id}/timeline` | viewer+ | Steps + agent messages + tool calls |
| POST | `/workflows/{id}:pause` / `:resume` / `:cancel` | rep+ (owner) / admin | Lifecycle control |
| POST | `/workflows/{id}:retry-step` | admin | Retry failed step `{step_key}` |
| GET | `/approvals?status=PENDING` | approver+ | Approval inbox |
| GET | `/approvals/{id}` | approver+ | Approval detail with context |
| POST | `/approvals/{id}/decision` | approver+ (role per approval) | `{decision: APPROVE|EDIT|REJECT|REQUEST_CHANGES, edited_payload?, reason?}` |
| GET | `/customers/{id}` | viewer+ | Customer 360 |
| GET | `/customers/{id}/memory` | viewer+ | Facts + episodes |
| DELETE | `/customers/{id}/memory` | admin | DSAR erase (soft→hard purge job) |
| POST | `/kb/documents` | admin | Upload (multipart) → indexing job |
| GET | `/kb/search?q=` | rep+ | Retrieval test console |
| GET/PUT | `/agents/{id}/permissions` | admin | Permission matrix |
| GET | `/integrations` | admin | Connector health |
| GET | `/audit?actor=&action=&from=&to=` | security_auditor, admin | Audit search |
| GET | `/reports/ops?period=` | approver+ | KPIs |
| GET | `/deployments`, `/deployments/{id}` | platform_engineer | Deployments + analyses |
| POST | `/deployments/{id}/analyze` | platform_engineer | Trigger Deployment Agent |
| POST | `/deployments/analyze-plan` | ci-service token | Upload `plan.json` from CI → returns `{risk, summary, findings}` |
| POST | `/deployments/{id}:rollback` | platform_engineer (+approval in prod) | Request rollback |
| POST | `/webhooks/email/{provider}` | signed | Gmail Pub/Sub push / Graph subscription |
| POST | `/webhooks/calendar/{provider}` | signed | Event responses |
| POST | `/webhooks/github` | HMAC | workflow_run events → Deployment Agent |
| WS | `/ws` | viewer+ | Realtime events: `workflow.updated`, `approval.created`, ... |

### 3.2 Key Schemas (Pydantic)

```python
class StartWorkflowRequest(BaseModel):
    type: Literal["sales_inquiry", "deployment_review"]
    trigger: dict[str, Any]
    customer_id: UUID | None = None
    autonomy_level: conint(ge=0, le=3) = 1


class ApprovalDecision(BaseModel):
    decision: Literal["APPROVE", "EDIT", "REJECT", "REQUEST_CHANGES"]
    edited_payload: dict[str, Any] | None = None
    reason: str | None = Field(None, max_length=2000)

    @model_validator(mode="after")
    def check(self):
        if self.decision == "EDIT" and not self.edited_payload:
            raise ValueError("edited_payload required for EDIT")
        if self.decision in ("REJECT", "REQUEST_CHANGES") and not self.reason:
            raise ValueError("reason required")
        return self
```

### 3.3 Approval Decision Flow (sequence)

```mermaid
sequenceDiagram
    participant UI
    participant API
    participant PG as PostgreSQL
    participant RS as Redis Stream
    participant W as Agent Worker
    UI->>API: POST /approvals/{id}/decision
    API->>API: RBAC check (required_role)
    API->>PG: UPDATE approvals SET status, decided_by (WHERE status='PENDING')
    API->>PG: INSERT audit_log
    API->>RS: XADD workflow.tasks {cmd:'resume', workflow_id, approval_id}
    API-->>UI: 200
    RS->>W: deliver
    W->>W: acquire wf lock, load checkpoint
    W->>W: graph.invoke(Command(resume=decision))
    W->>PG: checkpoint + step updates
    W-->>UI: pubsub workflow.updated
```

## 4. Agent Runtime (LangGraph)

### 4.1 Workflow State

```python
class InquiryAnalysis(BaseModel):
    intent: Literal[
        "sales_inquiry", "pricing", "demo_request", "support", "partnership", "spam", "other"
    ]
    urgency: Literal["low", "normal", "high"]
    entities: dict[str, Any]  # person, company, domain, products, budget hints, timeline
    language: str
    confidence: float


class Qualification(BaseModel):
    score: int  # 0..100
    breakdown: dict[str, int]  # budget, authority, need, timeline, icp_fit
    rationale: str
    route: Literal["ae", "nurture", "decline"]


class SalesInquiryState(TypedDict):
    workflow_id: str
    tenant_id: str
    autonomy_level: int
    trigger: dict
    plan: list[PlanStep]
    completed_steps: Annotated[list[str], operator.add]
    messages: Annotated[list[AgentEnvelope], operator.add]  # A2A log
    inquiry: InquiryAnalysis | None
    company: CompanyProfile | None
    knowledge: KnowledgeContext | None
    crm: CrmContext | None
    customer_memory: CustomerMemory | None
    qualification: Qualification | None
    draft: EmailDraft | None
    approval: ApprovalOutcome | None
    sent_message_id: str | None
    meeting: MeetingState | None
    followups: list[FollowUpTask]
    errors: Annotated[list[StepError], operator.add]
    usage: Usage
    status: str
```

### 4.2 Sales Inquiry Graph

```mermaid
flowchart TB
    START((start)) --> load_ctx[load_context<br/>working + long-term memory]
    load_ctx --> understand[email.understand]
    understand -->|spam/other| close_irrelevant[close: non-actionable]
    understand -->|support| handoff[route to support workflow]
    understand -->|sales intents| plan[supervisor.plan]
    plan --> fan{{parallel fan-out}}
    fan --> research[research.company]
    fan --> knowledge[knowledge.retrieve]
    fan --> crm_read[crm.retrieve_history]
    research & knowledge & crm_read --> join[join]
    join --> qualify[supervisor.qualify]
    qualify --> draft[email.draft_reply<br/>+ document.attach?]
    draft --> guard[guardrails.check]
    guard -->|fail| draft
    guard --> gate{policy gate}
    gate -->|REQUIRE_APPROVAL| hitl[[interrupt: approval]]
    hitl -->|approve/edit| send
    hitl -->|request changes| draft
    hitl -->|reject| crm_update
    gate -->|ALLOW| send[email.send]
    send --> crm_update[crm.upsert + log_activity]
    crm_update --> followup[followup.schedule]
    followup --> meeting{meeting requested<br/>or route=ae?}
    meeting -->|yes| cal[calendar.propose_slots]
    meeting -->|no| wait
    cal --> wait[[interrupt: wait for event/timer]]
    wait -->|reply received| understand_reply[email.understand_reply]
    understand_reply -->|slot accepted| book[calendar.create_event]
    understand_reply -->|question| plan
    understand_reply -->|opt-out| stop[stop cadence]
    wait -->|timer fired| followup_send[followup.next_touch]
    followup_send --> wait
    book --> consolidate
    stop --> consolidate
    followup_send -->|cadence exhausted| consolidate
    consolidate[memory.consolidate<br/>episode + facts] --> END((end))
```

### 4.3 Node Contract

Every node is wrapped by `@agent_node(agent_id, step_key, budget_cost)`, which:

1. Opens an OTel span (`agent.node`), with attributes `workflow_id`, `agent`, `step_key`, `attempt`.
2. Checks the budget (`usage.steps < max_steps`, tokens, wall-clock) and raises `BudgetExceeded` if over.
3. Inserts or updates the `workflow_steps` row (`running`).
4. Executes the agent logic. On `TransientError` it retries via LangGraph `RetryPolicy(max_attempts=3, backoff_factor=2, jitter=True)`.
5. Writes output and usage, appends an `AgentEnvelope(kind='result')`, and publishes `workflow.updated`.
6. On a permanent error it appends to `errors` and routes to `supervisor.replan`.

```python
def agent_node(agent_id: str, step_key: str):
    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(state: SalesInquiryState, config: RunnableConfig):
            ctx = RunContext.from_config(config, agent_id=agent_id, step_key=step_key)
            with tracer.start_as_current_span("agent.node", attributes=ctx.attrs()):
                await ctx.budget.check(state["usage"])
                async with ctx.step_recorder() as rec:
                    update = await fn(state, ctx)
                    rec.output(update)
                return update | {"completed_steps": [step_key]}

        return wrapper

    return deco
```

### 4.4 Supervisor Planner

- Input: trigger, inquiry analysis, workflow template (`templates/sales_inquiry.yaml`), similar past episodes (top 3).
- Output: `list[PlanStep{key, agent, depends_on[], params, optional}]`, validated against the template's allowed step set. The LLM may reorder or skip optional steps but cannot invent tools.
- Re-plan triggers: step failed permanently, confidence below 0.6, new inbound event, approver requested changes.

### 4.5 Lead Qualification

A hybrid of deterministic rules and an LLM:

```
icp_fit    (0-30): industry ∈ ICP, employee_count band, region         → rules on CompanyProfile
need       (0-25): LLM-judged fit of stated need to product capabilities (grounded in KB)
budget     (0-15): explicit/implicit budget signals
authority  (0-15): title seniority mapping
timeline   (0-15): stated timeline urgency
score = Σ ; route = ae (≥70) | nurture (40–69) | decline (<40)     # RULE-03
```
Weights are configurable per tenant in `tenants.settings.qualification`.

## 5. Tool Gateway & Policy Engine

### 5.1 Gateway

```python
class ToolGateway:
    async def call(self, ctx: RunContext, tool: str, args: dict) -> ToolResult:
        perm = await self.perms.get(ctx.tenant_id, ctx.agent_id, tool)
        if perm is None or perm.mode == "deny":
            await self.audit.deny(ctx, tool, args, reason="not_permitted")
            raise ToolNotPermitted(tool)

        schema_validate(tool, args)
        decision = self.policy.evaluate(PolicyInput(ctx=ctx, tool=tool, args=args, perm=perm))
        idem = idempotency_key(ctx.workflow_id, ctx.step_key, tool, canonical(args))

        inv = await self.invocations.get_or_create(ctx, tool, idem, redact(args), decision.kind)
        if inv.status == "succeeded":  # replay after crash → no duplicate side effect
            return inv.result

        if decision.kind == "DENY":
            raise PolicyDenied(decision.reasons)
        if decision.kind == "REQUIRE_APPROVAL" and not ctx.has_approval_for(inv.id):
            approval = await self.approvals.create(ctx, inv, decision)
            raise ApprovalRequired(approval.id)  # node catches → interrupt()

        async with self.breakers[tool_domain(tool)]:
            result = await self.mcp.call_tool(
                tool, args, agent_token=ctx.agent_jwt, idempotency_key=idem
            )
        await self.invocations.complete(inv.id, redact(result))
        await self.audit.record(ctx, "tool.call", tool, inv.id)
        return result
```

### 5.2 Policy Rules (`packages/aboa_policy/rules.yaml`)

```yaml
- id: RULE-01-new-external-contact
  when: { tool: email.send, "args.recipient.is_new_contact": true }
  unless: { "ctx.autonomy_level": { gte: 3 } }
  then: REQUIRE_APPROVAL
  reason: "First outbound email to new external contact"

- id: RULE-02-commercial-terms
  when: { tool: email.send, "draft.flags": { any_of: [pricing, discount, contract, commitment] } }
  then: REQUIRE_APPROVAL
  approver_role: approver

- id: RULE-03-decline
  when: { tool: email.send, "state.qualification.route": decline }
  then: REQUIRE_APPROVAL

- id: RULE-04-no-destructive-crm
  when: { tool: { in: [crm.delete, crm.merge] } }
  then: DENY

- id: RULE-05-calendar-hours
  when: { tool: cal.create_event, "args.within_working_hours": false }
  then: DENY

- id: RULE-06-opt-out
  when: { tool: { in: [email.send, task.create] }, "customer.opted_out": true }
  then: DENY

- id: RULE-08-prod-deploy
  when: { tool: gh.dispatch, "args.environment": prod }
  then: REQUIRE_APPROVAL
  approver_role: platform_approver

- id: autonomy-L1-default
  when: { "tool.side_effect": true, "ctx.autonomy_level": { lte: 1 } }
  then: REQUIRE_APPROVAL
```
Evaluation order: the first `DENY` wins. Otherwise any `REQUIRE_APPROVAL` applies. Otherwise `ALLOW`.

### 5.3 Default Permission Matrix

| Tool \ Agent | supervisor | email | research | crm | knowledge | calendar | document | followup | deploy |
|---|---|---|---|---|---|---|---|---|---|
| email.get / list | – | allow | – | – | – | – | – | allow | – |
| email.draft | – | allow | – | – | – | – | – | allow | – |
| email.send | – | approval | – | – | – | – | – | approval | – |
| web.search / fetch | – | – | allow | – | – | – | – | – | – |
| crm.search / get | allow | allow | – | allow | – | – | – | allow | – |
| crm.upsert / log_activity | – | – | – | allow | – | – | – | allow | – |
| kb.search | allow | allow | – | – | allow | – | allow | – | allow |
| cal.freebusy | – | – | – | – | – | allow | – | – | – |
| cal.create_event | – | – | – | – | – | approval | – | – | – |
| doc.render / store | – | – | – | – | – | – | allow | – | allow |
| task.create / timer.schedule | – | – | – | – | – | – | – | allow | – |
| gh.runs / logs, tf.show_plan | – | – | – | – | – | – | – | – | allow |
| gh.dispatch (retry/smoke/rollback) | – | – | – | – | – | – | – | – | approval |

### 5.4 Agent Identity

- The agent runtime mints a **short-lived agent JWT** (5 min, re-minted before expiry) per agent and workflow: `{iss: aboa-agent-runtime, aud: aboa-mcp, sub: "agent:email", tenant, wf: workflow_id, scopes: [allowed tools], iat, exp, jti}`, signed with an Ed25519 (EdDSA) private key from the secrets manager. Only the worker holds the private key; MCP servers hold the public key.
- MCP servers verify the signature, tenant, and that the scope includes the invoked tool. This is a second layer of enforcement in addition to the gateway.

## 6. MCP Servers

### 6.1 Tool Definitions (examples)

```python
# mcp-servers/mcp-email/server.py
mcp = FastMCP("aboa-email")


@mcp.tool()
async def email_send(draft_id: str, idempotency_key: str) -> SendResult:
    """Send a previously created and approved draft. Side-effecting."""


@mcp.tool()
async def email_draft(
    thread_id: str | None,
    to: list[EmailStr],
    subject: str,
    body_html: str,
    attachments: list[str] = [],
) -> Draft: ...


# mcp-servers/mcp-crm/server.py
@mcp.tool()
async def crm_upsert(
    entity: Literal["contact", "company", "deal"],
    match_on: dict,
    fields: dict,
    idempotency_key: str,
) -> CrmRecord: ...


# mcp-servers/mcp-calendar/server.py
@mcp.tool()
async def cal_freebusy(
    user_ids: list[str], window_start: datetime, window_end: datetime, tz: str
) -> list[FreeSlot]: ...
```

### 6.2 Adapter Interface

```python
class CrmAdapter(Protocol):
    async def search(self, q: CrmQuery) -> list[CrmRecord]: ...
    async def get(self, entity: str, id: str) -> CrmRecord: ...
    async def upsert(self, entity: str, match_on: dict, fields: dict) -> CrmRecord: ...
    async def log_activity(self, record_id: str, activity: Activity) -> str: ...


# implementations: HubSpotAdapter, SalesforceAdapter, MockCrmAdapter
```

### 6.3 Idempotency in MCP Servers

Each side-effecting tool stores `idempotency_key → provider_result` in its own small table (or in Redis with 30 d TTL). A repeated key returns the stored result without calling the provider again.

## 7. Memory Service

### 7.1 Interface

```python
class MemoryService:
    # Working
    async def get_working(self, wf_id) -> WorkingMemory
    async def put_working(self, wf_id, patch: dict)
    # Semantic
    async def search_knowledge(self, tenant, query: str, k=8, filters=None) -> list[Chunk]
    # Episodic
    async def record_episode(self, ep: Episode)
    async def similar_episodes(self, tenant, query: str, k=3) -> list[Episode]
    # Long-term
    async def customer_profile(self, tenant, customer_id) -> CustomerMemory
    async def upsert_facts(self, tenant, customer_id, facts: list[CandidateFact])
    async def forget_customer(self, tenant, customer_id)          # DSAR
```

### 7.2 Hybrid Retrieval SQL

```sql
WITH v AS (
  SELECT id, 1 - (embedding <=> :qvec) AS vscore
  FROM kb_chunks WHERE tenant_id = :t
  ORDER BY embedding <=> :qvec LIMIT 40
), k AS (
  SELECT id, ts_rank_cd(content_tsv, plainto_tsquery('english', :q)) AS kscore
  FROM kb_chunks WHERE tenant_id = :t AND content_tsv @@ plainto_tsquery('english', :q)
  ORDER BY kscore DESC LIMIT 40
)
SELECT c.*, COALESCE(1.0/(60+v_rank),0) + COALESCE(1.0/(60+k_rank),0) AS rrf
FROM kb_chunks c
LEFT JOIN (SELECT id, row_number() OVER (ORDER BY vscore DESC) v_rank FROM v) vr USING (id)
LEFT JOIN (SELECT id, row_number() OVER (ORDER BY kscore DESC) k_rank FROM k) kr USING (id)
WHERE vr.id IS NOT NULL OR kr.id IS NOT NULL
ORDER BY rrf DESC LIMIT :k;
```
The top results are then re-ranked (cross-encoder or LLM re-rank) down to the top 6.

### 7.3 Consolidation Algorithm

```
1. Build episode summary from state (inquiry, qualification, actions, outcome, approver edits).
2. LLM extracts candidate facts: [{category, fact, confidence}].
3. For each candidate: embed → find existing current facts for customer with cosine > 0.88.
     - none: insert.
     - same meaning: bump confidence = max(old,new), refresh source.
     - contradiction: set old.valid_to = now(), old.superseded_by = new.id; insert new.
4. Discard facts with confidence < 0.5 or matching PII-sensitive categories (health, etc.).
```

### 7.4 Document Ingestion

Upload → object storage → `ingestion` job: parse (PDF/HTML/MD/DOCX) → structure-aware chunking (≈800 tokens, 15% overlap, heading path in metadata) → embed in batches → upsert `kb_chunks` → set doc `indexed`. Re-upload with the same checksum is a no-op. A new version replaces the old chunks transactionally.

## 8. Durable Execution Details

| Mechanism | Detail |
|---|---|
| Consumer | `XREADGROUP GROUP agent-workers <pod> COUNT 10 BLOCK 5000 STREAMS stream:workflow.tasks >` |
| Lock | `SET wf:{id}:lock <pod> NX PX 60000`, renewed every 20 s; skip if held |
| Resume | `graph.ainvoke(Command(resume=payload), config={"configurable": {"thread_id": wf.thread_id}})` |
| Ack | `XACK` only after checkpoint commit |
| Reclaim | `XAUTOCLAIM ... min-idle 120000` every 30 s by each worker |
| Poison | After 5 failed executions (counted in `msgfail:*`; deliveries also grow while a lock is busy, so they are not counted) → `stream:dlq` + workflow `NEEDS_ATTENTION` |
| Timers | Scheduler polls `ZRANGEBYSCORE timers -inf now LIMIT 100` every 1 s under a leader lock, `XADD` the resume command, then `ZREM`. Timers are also persisted in Postgres `timers` table for rebuild |
| Circuit breaker | Per tool domain: open after 5 failures/30 s, half-open after 60 s |

## 9. Guardrails

| Check | Stage | Action on fail |
|---|---|---|
| Injection detector (heuristics + classifier) on inbound email/web content | Before LLM | Mark content `untrusted_high`; strip links; force autonomy ≤ L1 |
| Citation coverage: each product claim maps to a chunk | Post-draft | Regenerate (max 2) → approval with warning |
| PII leakage (other customers' data) | Post-draft | Block + regenerate |
| Commercial flags (pricing/discount/contract) | Post-draft | Set `draft.flags` → RULE-02 |
| Link/domain allow-list | Post-draft | Remove link |
| Tone/brand style | Post-draft | Soft warning in approval card |

## 10. Frontend (Operations Control Center)

### 10.1 Structure

```
apps/web/src/
  app/routes/        dashboard, workflows/[id], approvals, customers/[id], kb, agents,
                     integrations, audit, reports, deployments/[id]
  components/        PlanGraph (React Flow), StepTimeline, ApprovalCard, DiffViewer,
                     CitationList, MemoryFacts, PermissionMatrix, RiskBadge
  lib/api.ts         typed client (generated from OpenAPI via openapi-typescript)
  lib/ws.ts          WebSocket subscription → TanStack Query cache invalidation
  lib/auth.ts        OIDC PKCE
```

### 10.2 Approval Card Content

Header (action, risk badges, due time) · Proposed content (editable rich text) · Diff vs template · Context tabs: Inquiry, Research (with sources), CRM history, Knowledge citations, Qualification breakdown · Actions: Approve / Edit & Approve / Request changes / Reject.

## 11. Containerisation

### 11.1 Python Service Dockerfile (multi-stage)

```dockerfile
# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS builder
ENV PIP_NO_CACHE_DIR=1 UV_COMPILE_BYTECODE=1
RUN pip install uv
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev

FROM python:3.12-slim AS runtime
RUN groupadd -r app && useradd -r -g app -u 10001 app \
 && apt-get update && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder --chown=app:app /src/.venv /app/.venv
COPY --from=builder --chown=app:app /src/aboa_api /app/aboa_api
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD curl -fsS http://localhost:8000/api/v1/health/live || exit 1
CMD ["uvicorn", "aboa_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
```
Web: `node:20-alpine` build stage → `nginxinc/nginx-unprivileged:alpine` runtime.

### 11.2 Docker Compose (local)

```yaml
services:
  postgres:
    image: pgvector/pgvector:pg16
    environment: { POSTGRES_DB: aboa, POSTGRES_USER: aboa, POSTGRES_PASSWORD_FILE: /run/secrets/pg_password }
    secrets: [pg_password]
    healthcheck: { test: ["CMD-SHELL", "pg_isready -U aboa"], interval: 5s, retries: 10 }
    volumes: [pgdata:/var/lib/postgresql/data]
  redis:
    image: redis:7-alpine
    command: ["redis-server", "--appendonly", "yes"]
    healthcheck: { test: ["CMD", "redis-cli", "ping"], interval: 5s }
  api:
    build: { context: ../../apps/api, dockerfile: ../../deploy/docker/python.Dockerfile }
    env_file: .env
    depends_on: { postgres: { condition: service_healthy }, redis: { condition: service_healthy } }
    ports: ["8000:8000"]
  worker:     { build: ..., env_file: .env, deploy: { replicas: 2 }, depends_on: [api] }
  scheduler:  { build: ..., env_file: .env }
  ingestion:  { build: ..., env_file: .env }
  mcp-email:  { build: ..., env_file: .env, environment: { EMAIL_PROVIDER: mock } }
  mcp-crm:    { build: ..., env_file: .env, environment: { CRM_PROVIDER: mock } }
  mcp-calendar: { build: ..., environment: { CAL_PROVIDER: mock } }
  mcp-research: { build: ... }
  mcp-knowledge: { build: ... }
  mcp-docs:   { build: ... }
  mcp-tasks:  { build: ... }
  web:        { build: ../../apps/web, ports: ["5173:8080"] }
  otel-collector: { image: otel/opentelemetry-collector-contrib }
secrets:
  pg_password: { file: ./secrets/pg_password.txt }
volumes: { pgdata: {} }
```

### 11.3 Container Security

Non-root UID 10001 · read-only root filesystem (`/tmp` as tmpfs) · drop all Linux capabilities · no secrets in images (runtime injection) · Trivy scan fails the build on HIGH/CRITICAL findings · SBOM (Syft) · Cosign keyless signing · base images pinned by digest and kept current by Renovate.

### 11.4 Environment Configuration

| Variable | Source |
|---|---|
| `DATABASE_URL`, `REDIS_URL` | Secret manager → env |
| `ANTHROPIC_API_KEY` | Secret manager |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID` | Config |
| `AGENT_JWT_SIGNING_KEY` | Secret manager |
| `MCP_*_URL` | Config (service discovery) |
| `MODEL_SMALL/MEDIUM/LARGE` | Config (e.g. `claude-haiku-5-5`, `claude-sonnet-5-6`, `claude-opus-5-6`) |
| `ENVIRONMENT` | `dev` / `staging` / `prod` |

## 12. Terraform

### 12.1 Common Module Interface

Every cloud implements the same module names, input variables, and outputs so stacks look the same across clouds.

| Module | Key inputs | Key outputs |
|---|---|---|
| `network` | `name`, `cidr`, `az_count`, `tags` | `network_id`, `private_subnet_ids`, `public_subnet_ids` |
| `registry` | `name`, `immutable_tags` | `registry_url` |
| `database` | `name`, `version=16`, `size`, `ha`, `subnet_ids`, `backup_retention_days` | `endpoint`, `secret_ref` |
| `cache` | `name`, `size`, `ha`, `subnet_ids` | `endpoint`, `secret_ref` |
| `storage` | `name`, `versioning`, `lifecycle_days` | `bucket_name`, `bucket_url` |
| `secrets` | `name`, `secrets = map(string)` (names only; values set out-of-band) | `secret_refs` |
| `iam` | `name`, `service_names`, `permissions` | `workload_identities` |
| `compute` | `services = map(object{image, cpu, memory, min, max, port, env, secret_refs, health_path, ingress})` | `service_urls` |
| `lb` | `name`, `services`, `certificate`, `waf_enabled` | `public_endpoint` |
| `monitoring` | `name`, `alerts`, `notification_channels`, `log_retention_days` | `dashboard_url` |

### 12.2 Stack Example (AWS)

```hcl
# infra/stacks/aws/main.tf
terraform {
  required_version = ">= 1.7"
  required_providers { aws = { source = "hashicorp/aws", version = "~> 5.0" } }
  backend "s3" {}   # configured per env via -backend-config
}
provider "aws" { region = var.region  default_tags { tags = local.tags } }

locals { name = "aboa-${var.environment}"  tags = { app = "aboa", env = var.environment } }

module "network"  { source = "../../modules/aws/network"  name = local.name cidr = var.cidr az_count = var.az_count }
module "registry" { source = "../../modules/aws/registry" name = "aboa" }
module "database" {
  source     = "../../modules/aws/database"
  name       = local.name
  size       = var.db_size
  ha         = var.environment == "prod"
  subnet_ids = module.network.private_subnet_ids
}
module "cache"    { source = "../../modules/aws/cache"   name = local.name size = var.cache_size ha = var.environment == "prod" subnet_ids = module.network.private_subnet_ids }
module "storage"  { source = "../../modules/aws/storage" name = local.name versioning = true }
module "secrets"  { source = "../../modules/aws/secrets" name = local.name secrets = ["anthropic_api_key", "agent_jwt_key", "oidc_client_secret"] }
module "iam"      { source = "../../modules/aws/iam"     name = local.name service_names = keys(var.services) }
module "compute" {
  source   = "../../modules/aws/compute"
  name     = local.name
  services = { for k, s in var.services : k => merge(s, { image = "${module.registry.registry_url}/${k}@${var.image_digests[k]}" }) }
  subnet_ids          = module.network.private_subnet_ids
  workload_identities = module.iam.workload_identities
  secret_refs         = merge(module.secrets.secret_refs, { db = module.database.secret_ref, redis = module.cache.secret_ref })
}
module "lb"         { source = "../../modules/aws/lb" name = local.name services = module.compute.service_urls waf_enabled = true }
module "monitoring" { source = "../../modules/aws/monitoring" name = local.name alerts = var.alerts }

output "public_endpoint" { value = module.lb.public_endpoint }
```

### 12.3 Remote State

| Cloud | Backend | Key pattern |
|---|---|---|
| AWS | S3 (versioned, SSE-KMS) + DynamoDB lock | `aboa/{env}/terraform.tfstate` |
| Azure | `azurerm` Storage Account container | `aboa-{env}.tfstate` |
| GCP | `gcs` bucket (versioned) | prefix `aboa/{env}` |

The state bootstrap (bucket/table/storage account) lives in `infra/bootstrap/{cloud}` and is applied once.

### 12.4 Secrets in Terraform

Terraform creates the secret **containers** only. Secret values are written out-of-band (`aws secretsmanager put-secret-value` / a CI step reading GitHub Environment secrets) so they never appear in state. DB passwords use managed-secret features where available (RDS `manage_master_user_password`; Azure/GCP generate the password and write it directly to Key Vault / Secret Manager, with state encrypted and access restricted).

## 13. CI/CD (GitHub Actions)

### 13.1 Workflows

| File | Trigger | Jobs |
|---|---|---|
| `ci.yml` | PR, push | `lint` (ruff, mypy, eslint, tsc) → `unit` → `integration` (compose services) → `agent-evals` (golden set, threshold gate) → `security` (Semgrep, Bandit, pip-audit, npm audit, gitleaks) → `tf-validate` (fmt, validate, tflint, checkov per cloud) |
| `build.yml` | push to `main`, tags | Matrix over services: buildx multi-stage → Trivy → Syft SBOM → Cosign sign → push to ECR/ACR/AR (tagged `sha-<sha>`) → output digests |
| `deploy.yml` | `workflow_run` of build / `workflow_dispatch(cloud, env)` | `plan` → `deploy-agent-review` → `apply` → `deploy` → `health` → `smoke` → `report`; environments `dev`, `staging`, `prod` |
| `smoke.yml` | reusable / dispatch | Run API smoke suite against endpoint |
| `rollback.yml` | dispatch `(cloud, env, target_digest)` | Redeploy previous digest → health → smoke |
| `deploy-agent.yml` | `workflow_run` failure, dispatch | Run Deployment Agent RCA, post report |

### 13.2 deploy.yml (abridged)

```yaml
name: deploy
on:
  workflow_dispatch:
    inputs:
      cloud: { type: choice, options: [aws, azure, gcp], required: true }
      environment: { type: choice, options: [dev, staging, prod], required: true }
      digests: { type: string, required: true }   # JSON map service→digest
permissions: { id-token: write, contents: read, pull-requests: write }
concurrency: { group: deploy-${{ inputs.cloud }}-${{ inputs.environment }}, cancel-in-progress: false }

jobs:
  plan:
    runs-on: ubuntu-latest
    environment: ${{ inputs.environment }}-plan
    steps:
      - uses: actions/checkout@v4
      - uses: ./.github/actions/cloud-login        # OIDC federation per cloud
        with: { cloud: ${{ inputs.cloud }}, environment: ${{ inputs.environment }}, mode: plan }
      - uses: hashicorp/setup-terraform@v3
      - run: |
          cd infra/stacks/${{ inputs.cloud }}
          terraform init -backend-config=../../envs/${{ inputs.environment }}/${{ inputs.cloud }}.backend.hcl
          terraform plan -var-file=../../envs/${{ inputs.environment }}/${{ inputs.cloud }}.tfvars \
            -var 'image_digests=${{ inputs.digests }}' -out=tfplan
          terraform show -json tfplan > plan.json
      - uses: actions/upload-artifact@v4
        with: { name: tfplan, path: "infra/stacks/${{ inputs.cloud }}/tfplan\ninfra/stacks/${{ inputs.cloud }}/plan.json" }

  deploy-agent-review:
    needs: plan
    runs-on: ubuntu-latest
    outputs: { risk: ${{ steps.review.outputs.risk }} }
    steps:
      - uses: actions/download-artifact@v4
        with: { name: tfplan }
      - id: review
        run: |
          curl -fsS -X POST "$ABOA_URL/api/v1/deployments/analyze-plan" \
            -H "Authorization: Bearer ${{ secrets.ABOA_DEPLOY_TOKEN }}" \
            -F plan=@plan.json -F env=${{ inputs.environment }} -F cloud=${{ inputs.cloud }} > review.json
          echo "risk=$(jq -r .risk review.json)" >> "$GITHUB_OUTPUT"
      - run: test "${{ steps.review.outputs.risk }}" != "blocked"

  apply:
    needs: [plan, deploy-agent-review]
    runs-on: ubuntu-latest
    environment: ${{ inputs.environment }}     # prod has required reviewers
    steps:
      - uses: actions/checkout@v4
      - uses: ./.github/actions/cloud-login
        with: { cloud: ${{ inputs.cloud }}, environment: ${{ inputs.environment }}, mode: apply }
      - uses: actions/download-artifact@v4
        with: { name: tfplan }
      - run: cd infra/stacks/${{ inputs.cloud }} && terraform init ... && terraform apply -auto-approve tfplan

  verify:
    needs: apply
    uses: ./.github/workflows/smoke.yml
    with: { cloud: ${{ inputs.cloud }}, environment: ${{ inputs.environment }} }

  rollback-on-failure:
    needs: verify
    if: failure()
    uses: ./.github/workflows/rollback.yml
    with: { cloud: ${{ inputs.cloud }}, environment: ${{ inputs.environment }}, target: previous }
```

The application rollout uses the runtime's native revisions: ECS deployment circuit breaker with rollback, Container Apps revisions with traffic split, and Cloud Run revisions with traffic split. `/health/ready` gates each rollout.

### 13.3 Pipeline Promotion

```
main merge → build (digests D) → deploy(dev, D) → smoke ✓ → deploy(staging, D) → smoke ✓
          → release tag → deploy(prod, D) [required reviewers] → smoke ✓ → report
```

## 14. Deployment Agent (LLD)

### 14.1 Graph

```mermaid
flowchart LR
    T[trigger: plan uploaded / run failed / manual] --> C[classify request]
    C -->|plan review| P[parse plan.json → resource diff]
    P --> PR[risk rules + LLM summary]
    C -->|failure| L[fetch job logs → extract error window]
    L --> S[match known signatures<br/>+ RAG over runbooks]
    S --> RCA[LLM RCA + remediation]
    RCA --> D{transient &<br/>retry budget left?}
    D -->|yes, non-prod| RT[gh.dispatch retry]
    D -->|yes, prod| AP[[approval]] --> RT
    D -->|no| REP
    C -->|validate| H[health.check + smoke status]
    PR & RT & H --> REP[generate report → PR comment + object storage]
```

### 14.2 Plan Risk Rules (deterministic, before LLM)

| Condition in `resource_changes` | Risk |
|---|---|
| `delete` on DB instance, bucket, Key Vault, Redis, state resources | **blocked** (needs explicit override approval) |
| `replace` (`["delete","create"]`) on any stateful resource | high |
| IAM/policy/security group/NSG/firewall changes | high |
| Public exposure (0.0.0.0/0 ingress, public bucket ACL) | high |
| Only compute image/revision changes | low |
| Other create/update | medium |

The LLM writes the human-readable summary and explains the rules. **The LLM cannot lower the risk level set by the rules.**

### 14.3 Known Failure Signatures (seed)

| Signature (regex) | Classification | Remediation | Auto-retry |
|---|---|---|---|
| `Error acquiring the state lock` | transient/contention | wait & retry; verify no concurrent run | yes |
| `TooManyRequests|Throttling|429` | transient | backoff retry | yes |
| `ImagePullBackOff|manifest unknown` | config | verify digest exists in registry | no |
| `health check failed|unhealthy targets` | app | inspect app logs, recent config change; rollback | no (recommend rollback) |
| `AuthorizationFailed|AccessDenied` | IAM | check OIDC role permissions | no |
| `QuotaExceeded` | capacity | request quota / change size | no |

### 14.4 Deployment Agent Permissions

| Scope | Access |
|---|---|
| GitHub | `actions:read`, `contents:read`, `pull-requests:write` (comments), `actions:write` limited by server-side allow-list to `retry`, `smoke.yml`, `rollback.yml` |
| Cloud | Read-only monitoring/logs role per env (no apply/write) |
| Retries | Max 2 per run; never on `blocked`/`high` plan risk |
| Prod | Every `gh.dispatch` requires approval (RULE-08) |

## 15. Testing Strategy

| Level | Scope | Tools |
|---|---|---|
| Unit | services, policy evaluator, scoring, gateway, adapters | pytest, pytest-asyncio, vitest |
| Contract | MCP tool schemas; OpenAPI ↔ frontend client | schemathesis, generated types |
| Integration | API + Postgres + Redis + mock MCP | docker compose, testcontainers |
| Agent evals | intent accuracy, groundedness, qualification agreement, tool-choice correctness | golden datasets, LLM-as-judge, thresholds gate CI |
| Red team | prompt injection, data exfiltration, permission escalation | adversarial email corpus |
| Durability / chaos | kill worker mid-step; Redis failover; provider 5xx | chaos scripts; assert no duplicate side effects |
| E2E | Control Center flows | Playwright |
| Load | 1,000 concurrent workflows | k6 + mocked LLM |
| Infra | `terraform validate`, tflint, checkov; smoke per cloud | CI |

## 16. Observability Specification

| Signal | Name | Labels |
|---|---|---|
| Counter | `aboa_workflows_total` | type, status |
| Histogram | `aboa_step_duration_seconds` | agent, step |
| Counter | `aboa_tool_calls_total` | tool, decision, status |
| Histogram | `aboa_approval_wait_seconds` | action_type |
| Counter | `aboa_llm_tokens_total` | model, agent, direction |
| Gauge | `aboa_stream_lag` | stream |
| Counter | `aboa_guardrail_blocks_total` | check |

**Alerts:** API 5xx > 1% for 5 min · p95 > 1 s · stream lag > 500 for 10 min · DLQ > 0 · approval overdue > 10 · LLM error rate > 5% · daily cost > budget.
