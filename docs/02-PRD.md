# Product Requirements Document (PRD)

## Autonomous Business Operations Agent (ABOA)

| Field | Value |
|---|---|
| Document ID | ABOA-PRD-001 |
| Version | 1.0 |
| Status | Draft for Review |
| Date | 2026-12-26 |
| Traces To | ABOA-BRD-001 |

---

## 1. Product Vision

> *A Digital Operations Employee that reads, reasons, acts across business systems, and finishes the job safely, with humans in control of what matters.*

## 2. Personas

| Persona | Description | Key Needs |
|---|---|---|
| **Sam, Sales Rep** | Handles 30+ inbound leads per week | Pre-researched, qualified leads; one-click approval of drafts |
| **Maya, Sales Manager** | Oversees a team of 8 reps | Approval queue, policy control, team pipeline reports |
| **Omar, Ops Admin** | Configures workflows and integrations | Workflow config, agent permissions, connector health |
| **Priya, Platform Engineer** | Deploys and operates ABOA | Automated pipelines, multi-cloud IaC, deployment agent insights |
| **Lee, Security Officer** | Governance | Audit logs, RBAC, data retention, approval evidence |

## 3. User Stories

### 3.1 Business Workflow

| ID | User Story | Acceptance Criteria | BR Trace |
|---|---|---|---|
| US-01 | As Sam, I want inbound inquiries understood automatically so I don't have to triage my inbox. | Each email classified (intent, urgency, entities) within 60 s of arrival; confidence score shown | BR-01 |
| US-02 | As Sam, I want a company research brief attached to each lead. | Brief includes industry, size, HQ, recent news, tech signals, and source citations | BR-02 |
| US-03 | As Sam, I want replies grounded in our product docs. | Every product claim in a draft has a citation to a knowledge-base chunk | BR-03, BR-06 |
| US-04 | As Sam, I want existing CRM history considered. | Draft references prior interactions/deals when present; no duplicate contacts created | BR-04, BR-08 |
| US-05 | As Maya, I want leads scored consistently. | Score 0 to 100 with per-criterion breakdown and rationale; criteria configurable | BR-05 |
| US-06 | As Maya, I want to approve risky emails before they're sent. | Approval card shows draft, diff from template, risk reasons, and context; approve/edit/reject | BR-07 |
| US-07 | As Sam, I want meetings booked without email ping-pong. | Agent proposes 3 slots inside rep availability; on acceptance creates the event with a video link | BR-10 |
| US-08 | As Sam, I want follow-ups to happen automatically. | Follow-up cadence executes; stops on reply, opt-out, or meeting booked | BR-09 |
| US-09 | As Sam, I want the agent to remember customers. | On a repeat inquiry, the agent recalls prior conversations, preferences, and outcomes | BR-11 |
| US-10 | As Omar, I want to pause/resume/cancel workflows. | State changes in < 2 s; resumed workflow continues from its last checkpoint | BR-12, BR-15 |
| US-11 | As Lee, I want a full audit trail. | Every tool call logged with agent ID, inputs (PII-redacted), outputs, approval ref, timestamp | BR-13 |
| US-12 | As Omar, I want to configure which tools each agent may use. | Permission matrix editable by Admin role only; changes audited | BR-14 |
| US-13 | As Maya, I want weekly ops reports. | Report with volume, SLA, conversion, approval stats; exportable PDF/CSV | BR-16 |

### 3.2 Platform & Deployment

| ID | User Story | Acceptance Criteria | BR Trace |
|---|---|---|---|
| US-20 | As Priya, I want every push tested and built automatically. | PR pipeline runs lint, tests, SAST, image build in < 15 min | BR-18 |
| US-21 | As Priya, I want to deploy to any cloud with the same pipeline. | `cloud` input selects AWS/Azure/GCP; same image digest deployed | BR-17 |
| US-22 | As Priya, I want Terraform plans analysed before apply. | Deployment Agent summarises plan, flags destroy/replace and security changes | BR-19 |
| US-23 | As Priya, I want failed deployments diagnosed. | Agent reads logs and produces root-cause summary + remediation in < 5 min | BR-19 |
| US-24 | As Lee, I want production changes approved by a named human. | Prod job blocked until approval by a user with `deploy:prod:approve`; recorded in audit | BR-19, RULE-08 |
| US-25 | As Priya, I want one-click rollback. | Rollback to previous image/revision completes in < 10 min; health checks pass | BR-20 |

## 4. Functional Requirements

### 4.1 Workflow Orchestration (Supervisor)

| ID | Requirement |
|---|---|
| FR-SUP-01 | The Supervisor shall build an execution plan (ordered/parallel steps) from the triggering event and workflow template. |
| FR-SUP-02 | The Supervisor shall delegate steps to specialist agents via typed A2A messages. |
| FR-SUP-03 | The Supervisor shall re-plan when a step fails, returns low confidence, or new information arrives. |
| FR-SUP-04 | The Supervisor shall enforce a per-workflow budget (max steps, tokens, wall-clock time). |
| FR-SUP-05 | The Supervisor shall persist state at every step (checkpoint) so it can resume. |
| FR-SUP-06 | The Supervisor shall pause at HITL gates and resume on approval decision. |

### 4.2 Specialist Agents

| Agent | ID | Capabilities | Tools (MCP) |
|---|---|---|---|
| **Email Agent** | FR-EML | Ingest, classify intent/urgency, extract entities, draft replies, send approved emails, track threads | `email.list`, `email.get`, `email.draft`, `email.send`* |
| **Research Agent** | FR-RES | Company/person enrichment, news, website summarisation, source citations | `web.search`, `web.fetch`, `enrich.company` |
| **CRM Agent** | FR-CRM | Lookup/dedupe contacts & accounts, read history, create/update leads, log activities, set stage | `crm.search`, `crm.get`, `crm.upsert`, `crm.log_activity` |
| **Knowledge Agent** | FR-KNW | Agentic RAG over product docs: query rewriting, multi-hop retrieval, re-ranking, self-check grounding | `kb.search`, `kb.get_chunk` |
| **Calendar Agent** | FR-CAL | Availability lookup, slot proposals, event creation with conferencing, reschedule/cancel | `cal.freebusy`, `cal.create_event`*, `cal.update_event` |
| **Document Agent** | FR-DOC | Generate proposals, one-pagers, research briefs, reports from templates; store in object storage | `doc.render`, `doc.store`, `doc.get` |
| **Follow-Up Agent** | FR-FUP | Schedule and run follow-up cadences, detect replies/opt-outs, escalate stalled workflows | `task.create`, `task.update`, `timer.schedule` |
| **Deployment Agent** | FR-DEP | Analyse deploy requests, config, Terraform plans, CI results, logs; RCA; safe retry; health/smoke checks; reports | `gh.runs`, `gh.logs`, `tf.show_plan`, `health.check`, `gh.dispatch`* |

\* Tools marked with an asterisk are **side-effecting** and are subject to policy/approval checks.

### 4.3 Reference Workflow: Sales Inquiry

| Step | Agent | Output | HITL? |
|---|---|---|---|
| 1. Understand inquiry | Email | `InquiryAnalysis` (intent, entities, urgency) | No |
| 2. Research company | Research | `CompanyProfile` with citations | No |
| 3. Search product knowledge | Knowledge | `KnowledgeContext` (chunks + citations) | No |
| 4. Retrieve CRM history | CRM | `CrmContext` (contact, account, deals, activities) | No |
| 5. Qualify lead | Supervisor (scoring tool) | `Qualification` (score, breakdown, route) | No |
| 6. Generate response | Email (+ Document for attachments) | `EmailDraft` | — |
| 7. Request approval | Supervisor | `ApprovalRequest` | **Yes, if policy matches** |
| 8. Send response | Email | Sent message ID | — |
| 9. Update CRM | CRM | Upserted lead + activity log | No |
| 10. Create follow-up tasks | Follow-Up | Tasks + timers | No |
| 11. Coordinate meeting | Calendar | Proposed slots → event | Optional |
| 12. Remember customer | Memory service | Episodic + long-term memory updated | No |
| 13. Continue until completion | Follow-Up / Supervisor | Workflow state = `COMPLETED` | — |

Steps 2, 3, and 4 run **in parallel**.

### 4.4 Memory

| ID | Memory Type | Requirement | Store |
|---|---|---|---|
| FR-MEM-01 | Working | Current task state, plan, intermediate results; TTL bound to workflow | Redis + LangGraph checkpoints (PostgreSQL) |
| FR-MEM-02 | Semantic | Company/product knowledge searchable by meaning | pgvector |
| FR-MEM-03 | Episodic | Record of each workflow's actions, decisions, outcomes; retrievable as "similar past cases" | PostgreSQL + pgvector |
| FR-MEM-04 | Long-term | Customer/org profile facts, preferences, relationship history; versioned with provenance | PostgreSQL + pgvector |
| FR-MEM-05 | Governance | Memory entries carry source, confidence, timestamp; support right-to-be-forgotten deletion | All |

### 4.5 Human-in-the-Loop

| ID | Requirement |
|---|---|
| FR-HITL-01 | Approval policies are declarative rules (action type, risk factors, workflow, autonomy level). |
| FR-HITL-02 | Approvers can **Approve**, **Edit & Approve**, **Reject (with reason)**, or **Request Changes** (agent regenerates). |
| FR-HITL-03 | Approvals are delivered via the Control Center and optional Slack/Teams/email notification. |
| FR-HITL-04 | SLA timers escalate unanswered approvals (RULE-09). |
| FR-HITL-05 | Autonomy levels per workflow: L0 (suggest only), L1 (approve all side effects), L2 (approve high-risk only), L3 (fully autonomous within policy). |

### 4.6 Operations Control Center (Frontend)

| Screen | Purpose |
|---|---|
| **Dashboard** | Live KPIs: active workflows, SLA, approvals pending, success/failure rate, LLM cost |
| **Workflows** | List/filter; detail view with plan graph, step timeline, agent messages, tool calls |
| **Approvals Inbox** | Pending approvals with context, diff, risk reasons; bulk actions |
| **Customers / Memory** | Customer 360: profile, long-term memory facts, episode history |
| **Knowledge Base** | Upload/manage docs, indexing status, retrieval test console |
| **Agents & Permissions** | Agent identities, tool permission matrix, autonomy levels |
| **Integrations** | MCP server/connector status, OAuth connections, health |
| **Audit Log** | Searchable immutable log; export |
| **Reports** | Ops reports; schedule & export |
| **Deployments** | Pipeline runs, Deployment Agent analyses, approvals, rollback button |

### 4.7 Deployment & DevOps

| ID | Requirement |
|---|---|
| FR-OPS-01 | Multi-stage Dockerfiles for `api`, `worker`, `mcp-*`, `web`; non-root, minimal base images. |
| FR-OPS-02 | Docker Compose for local full stack (Postgres+pgvector, Redis, API, workers, MCP servers, web, mock connectors). |
| FR-OPS-03 | Terraform modules with a common interface per cloud: `network`, `compute`, `database`, `cache`, `storage`, `secrets`, `lb`, `iam`, `monitoring`. |
| FR-OPS-04 | Remote state per cloud (S3+DynamoDB / Azure Storage / GCS) with locking; one state per environment. |
| FR-OPS-05 | GitHub Actions: CI (test, lint, SAST, dependency scan, image scan), build & push, `terraform fmt/validate/plan`, apply, deploy, health check, smoke test. |
| FR-OPS-06 | Environments: `dev` (auto on main), `staging` (auto after dev passes), `prod` (manual approval). |
| FR-OPS-07 | Rollback: redeploy previous image digest; Terraform revert via Git revert + plan/apply. |
| FR-OPS-08 | Deployment Agent read-only by default; may trigger only allow-listed workflows (`retry`, `smoke-test`, `rollback`); prod requires approval. |

## 5. Non-Functional Requirements

| ID | Category | Requirement |
|---|---|---|
| NFR-01 | Performance | API p95 latency < 300 ms (non-LLM endpoints); inquiry → draft ready p95 < 3 min |
| NFR-02 | Throughput | 1,000 concurrent workflows; 10,000 inquiries/day per tenant |
| NFR-03 | Availability | 99.9% for API/Control Center in prod |
| NFR-04 | Durability | No workflow state loss on pod/node failure; RPO ≤ 5 min, RTO ≤ 1 h |
| NFR-05 | Idempotency | Side-effecting tool calls idempotent via idempotency keys; no duplicate emails/events |
| NFR-06 | Security | OIDC SSO, RBAC, TLS 1.2+, AES-256 at rest, secrets in cloud secret manager, OWASP ASVS L2 |
| NFR-07 | Privacy | PII redaction in logs/traces; data retention configurable; DSAR export/delete |
| NFR-08 | Observability | OpenTelemetry traces across agents/tools; structured logs; metrics; LLM traces (tokens, cost, latency) |
| NFR-09 | Scalability | Stateless API and workers scale horizontally; autoscaling on queue depth |
| NFR-10 | Portability | Same container images on AWS/Azure/GCP; no cloud-specific code in app layer (adapters only) |
| NFR-11 | Cost | Per-workflow token budget; dashboard of cost per workflow/tenant |
| NFR-12 | Quality | ≥ 80% unit test coverage on core services; agent evaluation suite with golden datasets |
| NFR-13 | Accessibility | Control Center WCAG 2.1 AA |
| NFR-14 | Safety | Prompt-injection defences; agents cannot call tools outside their permission set |

## 6. AI Quality Requirements

| Metric | Target | Method |
|---|---|---|
| Intent classification accuracy | ≥ 95% | Labelled eval set (500 emails) |
| Draft groundedness (claims supported by citations) | ≥ 98% | LLM-as-judge + human sample |
| Qualification agreement with sales managers | ≥ 85% | Blind comparison on 200 leads |
| Approval edit rate (drafts needing edits) | ≤ 20% after 30 days | Approval telemetry |
| Prompt-injection resistance | 100% of red-team suite blocked from unauthorised tool calls | Red-team test suite in CI |

## 7. Release Plan Summary

| Release | Content |
|---|---|
| **MVP (R1)** | Supervisor + Email, CRM, Knowledge agents; HITL; working memory; Control Center (workflows, approvals); Docker Compose |
| **R2** | Research, Calendar, Follow-Up, Document agents; episodic & long-term memory; reports; AWS deploy via CI/CD |
| **R3** | Azure + GCP Terraform; staging/prod pipelines; rollback |
| **R4** | Deployment Agent; full safety controls; hardening & pilot |

Detailed phases: see ABOA-PHASE-001.

## 8. Dependencies

- LLM provider API (Anthropic Claude; model tiering, e.g. a smaller model for classification and a larger model for planning/drafting).
- CRM sandbox (HubSpot developer account or Salesforce Developer Edition).
- Google Workspace / Microsoft 365 test tenant.
- Web search API (e.g. Tavily/Brave/Bing).
- Cloud accounts with permissions for Terraform service principals.

## 9. Open Questions

| # | Question | Owner |
|---|---|---|
| Q1 | Which CRM is primary for v1, HubSpot or Salesforce? | Sales Ops |
| Q2 | Should approvals be available in Slack/Teams in MVP? | Product |
| Q3 | Per-tenant data residency requirement in pilot? | Security |
| Q4 | Which vector DB long term: pgvector only, or a dedicated store (Qdrant) at scale? | Architecture |
