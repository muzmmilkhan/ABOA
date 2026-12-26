"""Core schema: identity, customers, workflows, tools, approvals, audit, deployments + RLS.

Revision ID: 0001
Revises:
Create Date: 2026-12-26

Mirrors LLD section 2.2. SQL runs through SQLAlchemy ``text()``: never write ``:word`` (it
becomes a bind parameter); put a space after colons in JSON literals.

Row-Level Security isolates tenants: the application connects as a
login role that is a member of ``aboa_app`` (never the table owner), and every transaction
sets ``app.tenant_id``. With no tenant set, tenant tables return zero rows.
"""

from collections.abc import Sequence

from alembic import op

from aboa_common.db.sqlscript import execute_script

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Tables carrying tenant_id that get the standard isolation policy.
TENANT_TABLES = [
    "users",
    "agent_permissions",
    "customers",
    "workflows",
    "workflow_steps",
    "agent_messages",
    "tool_invocations",
    "approvals",
    "audit_log",
]

AGENTS = [
    ("agent:supervisor", "Business Operations Supervisor", "large"),
    ("agent:email", "Email Agent", "large"),
    ("agent:research", "Research Agent", "medium"),
    ("agent:crm", "CRM Agent", "small"),
    ("agent:knowledge", "Knowledge Agent", "medium"),
    ("agent:calendar", "Calendar Agent", "small"),
    ("agent:document", "Document Agent", "large"),
    ("agent:followup", "Follow-Up Agent", "small"),
    ("agent:deploy", "Deployment Agent", "large"),
]

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'aboa_app') THEN
    CREATE ROLE aboa_app NOLOGIN;
  END IF;
END $$;

CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at = now(); RETURN NEW; END $$;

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
  id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  model_tier TEXT NOT NULL CHECK (model_tier IN ('small','medium','large')),
  prompt_version TEXT NOT NULL,
  enabled BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE agent_permissions (
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  agent_id TEXT NOT NULL REFERENCES agents(id),
  tool_name TEXT NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('allow','approval','deny')),
  constraints JSONB NOT NULL DEFAULT '{}',
  updated_by UUID REFERENCES users(id),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, agent_id, tool_name)
);

CREATE TABLE customers (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  kind TEXT NOT NULL CHECK (kind IN ('person','organization')),
  name TEXT NOT NULL,
  primary_email CITEXT,
  domain TEXT,
  crm_ref TEXT,
  organization_id UUID REFERENCES customers(id),
  opted_out BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_customers_email ON customers (tenant_id, primary_email);
CREATE INDEX ix_customers_domain ON customers (tenant_id, domain);

CREATE TYPE workflow_status AS ENUM
 ('PENDING','RUNNING','WAITING_APPROVAL','WAITING_EVENT','RETRYING',
  'PAUSED','NEEDS_ATTENTION','COMPLETED','FAILED','CANCELLED');

CREATE TABLE workflows (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  type TEXT NOT NULL,
  status workflow_status NOT NULL DEFAULT 'PENDING',
  autonomy_level SMALLINT NOT NULL DEFAULT 1 CHECK (autonomy_level BETWEEN 0 AND 3),
  customer_id UUID REFERENCES customers(id),
  owner_user_id UUID REFERENCES users(id),
  trigger JSONB NOT NULL,
  plan JSONB,
  result JSONB,
  budget JSONB NOT NULL DEFAULT '{"max_steps": 60, "max_tokens": 400000, "max_minutes": 20160}',
  usage JSONB NOT NULL DEFAULT '{"steps": 0, "tokens": 0, "cost_usd": 0}',
  thread_id TEXT NOT NULL UNIQUE,
  error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ
);
CREATE INDEX ix_workflows_status ON workflows (tenant_id, status, updated_at DESC);
CREATE INDEX ix_workflows_created ON workflows (tenant_id, created_at DESC, id DESC);

CREATE TABLE workflow_steps (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_id UUID NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  step_key TEXT NOT NULL,
  agent_id TEXT NOT NULL REFERENCES agents(id),
  status TEXT NOT NULL
    CHECK (status IN ('queued','running','succeeded','failed','skipped','waiting')),
  attempt SMALLINT NOT NULL DEFAULT 1,
  input JSONB, output JSONB, error TEXT,
  tokens_in INT NOT NULL DEFAULT 0, tokens_out INT NOT NULL DEFAULT 0,
  cost_usd NUMERIC(10,5) NOT NULL DEFAULT 0,
  started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ,
  UNIQUE (workflow_id, step_key, attempt)
);

CREATE TABLE agent_messages (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_id UUID NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  correlation_id UUID NOT NULL,
  sender TEXT NOT NULL, recipient TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('task','result','query','event')),
  intent TEXT NOT NULL,
  payload JSONB NOT NULL,
  trace_id TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_agent_messages_wf ON agent_messages (workflow_id, created_at);

CREATE TABLE tool_invocations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  workflow_id UUID REFERENCES workflows(id),
  step_id UUID REFERENCES workflow_steps(id),
  agent_id TEXT NOT NULL,
  tool_name TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  args_redacted JSONB NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('ALLOW','DENY','REQUIRE_APPROVAL')),
  status TEXT NOT NULL CHECK (status IN ('pending','succeeded','failed','blocked')),
  result_redacted JSONB,
  latency_ms INT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, idempotency_key)
);
CREATE INDEX ix_tool_invocations_wf ON tool_invocations (workflow_id, created_at);

CREATE TABLE approvals (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  workflow_id UUID NOT NULL REFERENCES workflows(id),
  tool_invocation_id UUID REFERENCES tool_invocations(id),
  action_type TEXT NOT NULL,
  risk_reasons TEXT[] NOT NULL,
  proposal JSONB NOT NULL,
  context JSONB NOT NULL,
  status TEXT NOT NULL DEFAULT 'PENDING'
    CHECK (status IN ('PENDING','APPROVED','EDITED','REJECTED','CHANGES_REQUESTED',
                      'EXPIRED','ESCALATED')),
  assignee_user_id UUID REFERENCES users(id),
  required_role TEXT NOT NULL DEFAULT 'approver',
  decided_by UUID REFERENCES users(id),
  decision_payload JSONB,
  due_at TIMESTAMPTZ NOT NULL,
  decided_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_approvals_status ON approvals (tenant_id, status, due_at);

CREATE TABLE audit_log (
  id BIGSERIAL PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  actor_type TEXT NOT NULL CHECK (actor_type IN ('user','agent','system')),
  actor_id TEXT NOT NULL,
  action TEXT NOT NULL,
  resource_type TEXT NOT NULL,
  resource_id TEXT,
  details JSONB NOT NULL,
  approval_id UUID,
  trace_id TEXT,
  prev_hash TEXT,
  hash TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX ix_audit_tenant_time ON audit_log (tenant_id, created_at DESC);
CREATE INDEX ix_audit_actor ON audit_log (tenant_id, actor_id);

-- Platform-level (not tenant scoped): accessed by platform engineers only.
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
  kind TEXT NOT NULL CHECK (kind IN ('plan_review','failure_rca','validation','report')),
  risk TEXT CHECK (risk IN ('low','medium','high','blocked')),
  summary TEXT NOT NULL,
  findings JSONB NOT NULL,
  recommendations JSONB,
  report_uri TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TRIGGER trg_customers_updated BEFORE UPDATE ON customers
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_workflows_updated BEFORE UPDATE ON workflows
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_agent_permissions_updated BEFORE UPDATE ON agent_permissions
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Login lookup happens before the tenant is known, so it runs as the owner (bypasses RLS)
-- and returns only the caller's own identity. First login binds the IdP subject to a
-- pre-provisioned user matched by verified email, only when that email is unambiguous.
CREATE FUNCTION aboa_resolve_identity(p_sub TEXT, p_email TEXT)
RETURNS TABLE (user_id UUID, tenant_id UUID, email CITEXT, display_name TEXT, roles TEXT[])
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
#variable_conflict use_column
DECLARE
  v_id UUID;
  v_count INT;
BEGIN
  SELECT u.id INTO v_id FROM users u WHERE u.oidc_sub = p_sub;
  IF v_id IS NULL AND p_email IS NOT NULL THEN
    SELECT count(*) INTO v_count FROM users u
      WHERE u.email = p_email::citext AND u.oidc_sub IS NULL;
    IF v_count = 1 THEN
      UPDATE users u SET oidc_sub = p_sub
        WHERE u.email = p_email::citext AND u.oidc_sub IS NULL
        RETURNING u.id INTO v_id;
    END IF;
  END IF;
  RETURN QUERY
    SELECT u.id, u.tenant_id, u.email, u.display_name, u.roles FROM users u WHERE u.id = v_id;
END $$;
REVOKE ALL ON FUNCTION aboa_resolve_identity(TEXT, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION aboa_resolve_identity(TEXT, TEXT) TO aboa_app;
"""

TENANT_PREDICATE = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def _rls_sql() -> str:
    stmts = [
        "ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;",
        "CREATE POLICY tenant_isolation ON tenants "
        "USING (id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);",
    ]
    for t in TENANT_TABLES:
        stmts.append(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;")
        stmts.append(
            f"CREATE POLICY tenant_isolation ON {t} "
            f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE});"
        )
    return "\n".join(stmts)


GRANTS = """
GRANT USAGE ON SCHEMA public TO aboa_app;
GRANT SELECT ON tenants, agents TO aboa_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON users, agent_permissions, customers, workflows,
  workflow_steps, agent_messages, tool_invocations, approvals, deployments,
  deployment_analyses TO aboa_app;
-- Audit log is append-only for the application (BR-13).
GRANT SELECT, INSERT ON audit_log TO aboa_app;
GRANT USAGE ON SEQUENCE audit_log_id_seq TO aboa_app;
"""


def upgrade() -> None:
    execute_script(SCHEMA)
    execute_script(_rls_sql())
    execute_script(GRANTS)
    values = ",".join(f"('{i}', '{n}', '{t}', 'v0')" for i, n, t in AGENTS)
    op.execute(f"INSERT INTO agents (id, display_name, model_tier, prompt_version) VALUES {values}")  # noqa: S608


def downgrade() -> None:
    execute_script(
        """
        DROP FUNCTION IF EXISTS aboa_resolve_identity(TEXT, TEXT);
        DROP TABLE IF EXISTS deployment_analyses, deployments, audit_log, approvals,
          tool_invocations, agent_messages, workflow_steps, workflows, customers,
          agent_permissions, agents, users, tenants CASCADE;
        DROP TYPE IF EXISTS workflow_status;
        DROP FUNCTION IF EXISTS set_updated_at();
        """
    )
