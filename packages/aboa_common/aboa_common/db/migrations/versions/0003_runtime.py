"""Runtime schema: durable timers, replay copy of tool results, runtime helper functions.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-26

* ``timers``: source of truth for durable timers (LLD section 8); the scheduler mirrors
  scheduled timers into the Redis ``timers`` sorted set and can rebuild it from here.
* ``tool_invocations.result``: full tool result kept for crash replay (the gateway returns it
  instead of calling the tool again). ``result_redacted`` remains the display/audit copy.
* SECURITY DEFINER functions for the cross-tenant reads the scheduler needs before a tenant is
  known. They return identifiers and scheduling data only, never business content.
"""

from collections.abc import Sequence

from aboa_common.db.sqlscript import execute_script

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PREDICATE = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"

# Interpolates only the module constant PREDICATE.
SCHEMA = f"""
ALTER TABLE tool_invocations ADD COLUMN result JSONB;

CREATE TABLE timers (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  workflow_id UUID NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  due_at TIMESTAMPTZ NOT NULL,
  payload JSONB NOT NULL DEFAULT '{{}}',
  status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled','fired','cancelled')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  fired_at TIMESTAMPTZ
);
CREATE INDEX ix_timers_due ON timers (due_at) WHERE status = 'scheduled';
CREATE INDEX ix_timers_workflow ON timers (workflow_id);
ALTER TABLE timers ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON timers USING ({PREDICATE}) WITH CHECK ({PREDICATE});
GRANT SELECT, INSERT, UPDATE ON timers TO aboa_app;

CREATE FUNCTION aboa_scheduled_timers()
RETURNS TABLE (id UUID, tenant_id UUID, workflow_id UUID, kind TEXT, due_at TIMESTAMPTZ,
               payload JSONB)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT t.id, t.tenant_id, t.workflow_id, t.kind, t.due_at, t.payload
  FROM timers t WHERE t.status = 'scheduled' ORDER BY t.due_at
$$;

CREATE FUNCTION aboa_stalled_workflows(p_idle_seconds INT)
RETURNS TABLE (workflow_id UUID, tenant_id UUID, status workflow_status)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT w.id, w.tenant_id, w.status FROM workflows w
  WHERE w.status IN ('PENDING', 'RUNNING', 'RETRYING')
    AND w.updated_at < now() - make_interval(secs => p_idle_seconds)
  ORDER BY w.updated_at LIMIT 500
$$;

REVOKE ALL ON FUNCTION aboa_scheduled_timers() FROM PUBLIC;
REVOKE ALL ON FUNCTION aboa_stalled_workflows(INT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION aboa_scheduled_timers() TO aboa_app;
GRANT EXECUTE ON FUNCTION aboa_stalled_workflows(INT) TO aboa_app;
"""  # noqa: S608


def upgrade() -> None:
    execute_script(SCHEMA)


def downgrade() -> None:
    execute_script(
        """
        DROP FUNCTION IF EXISTS aboa_stalled_workflows(INT);
        DROP FUNCTION IF EXISTS aboa_scheduled_timers();
        DROP TABLE IF EXISTS timers;
        ALTER TABLE tool_invocations DROP COLUMN IF EXISTS result;
        """
    )
