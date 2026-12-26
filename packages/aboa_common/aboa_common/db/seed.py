"""Idempotent dev seed: demo tenant, one user per role, sample workflows.

``python -m aboa_common.db.seed`` (uses ABOA_MIGRATION_DATABASE_URL; refuses non-dev envs).
"""

import asyncio
import json
import os
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from aboa_common.db.session import create_engine

DEMO_TENANT = uuid.UUID("00000000-0000-4000-8000-000000000001")
DEMO_USERS = [
    ("admin@aboa.local", "Omar (Ops Admin)", ["admin"]),
    ("approver@aboa.local", "Maya (Sales Manager)", ["approver"]),
    ("rep@aboa.local", "Sam (Sales Rep)", ["rep"]),
    ("viewer@aboa.local", "Viewer", ["viewer"]),
    ("platform@aboa.local", "Priya (Platform Engineer)", ["platform_engineer"]),
    ("auditor@aboa.local", "Lee (Security Officer)", ["security_auditor"]),
]


async def seed(url: str) -> None:
    engine = create_engine(url)
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO tenants (id, name) VALUES (:id, 'Acme Demo') ON CONFLICT DO NOTHING"),
            {"id": DEMO_TENANT},
        )
        for email, name, roles in DEMO_USERS:
            await conn.execute(
                text(
                    "INSERT INTO users (tenant_id, email, display_name, roles) "
                    "VALUES (:t, :e, :n, :r) ON CONFLICT (tenant_id, email) DO NOTHING"
                ),
                {"t": DEMO_TENANT, "e": email, "n": name, "r": roles},
            )
        existing = await conn.scalar(
            text("SELECT count(*) FROM workflows WHERE tenant_id = :t"), {"t": DEMO_TENANT}
        )
        if not existing:
            await _seed_workflows(conn)
    await engine.dispose()


async def _seed_workflows(conn: AsyncConnection) -> None:
    rep = await conn.scalar(text("SELECT id FROM users WHERE email = 'rep@aboa.local'"))
    now = datetime.now(UTC)
    samples = [
        ("WAITING_APPROVAL", "Interested in your platform for our sales team", "Northwind"),
        ("COMPLETED", "Demo request", "Contoso"),
        ("RUNNING", "Pricing for 50 users", "Fabrikam"),
    ]
    for i, (status, subject, company) in enumerate(samples):
        wf_id = uuid.uuid4()
        created = now - timedelta(hours=3 - i)
        await conn.execute(
            text(
                "INSERT INTO workflows (id, tenant_id, type, status, owner_user_id, trigger, "
                "thread_id, created_at, completed_at) VALUES (:id, :t, 'sales_inquiry', "
                "CAST(:s AS workflow_status), :o, CAST(:trig AS jsonb), :th, :c, :done)"
            ),
            {
                "id": wf_id,
                "t": DEMO_TENANT,
                "s": status,
                "o": rep,
                "trig": json.dumps({"source": "seed", "subject": subject, "company": company}),
                "th": f"wf-{wf_id}",
                "c": created,
                "done": now if status == "COMPLETED" else None,
            },
        )
        steps = [
            ("understand_inquiry", "agent:email"),
            ("research_company", "agent:research"),
            ("retrieve_crm_history", "agent:crm"),
        ]
        for j, (key, agent) in enumerate(steps):
            await conn.execute(
                text(
                    "INSERT INTO workflow_steps (workflow_id, tenant_id, step_key, agent_id, "
                    "status, started_at, finished_at) VALUES (:w, :t, :k, :a, 'succeeded', :s, :f)"
                ),
                {
                    "w": wf_id,
                    "t": DEMO_TENANT,
                    "k": key,
                    "a": agent,
                    "s": created + timedelta(seconds=10 * j),
                    "f": created + timedelta(seconds=10 * j + 8),
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO agent_messages (workflow_id, tenant_id, correlation_id, sender, "
                    "recipient, kind, intent, payload, created_at) VALUES (:w, :t, :c, "
                    "'agent:supervisor', :a, 'task', :k, '{}', :ts)"
                ),
                {
                    "w": wf_id,
                    "t": DEMO_TENANT,
                    "c": uuid.uuid4(),
                    "a": agent,
                    "k": key,
                    "ts": created + timedelta(seconds=10 * j),
                },
            )


if __name__ == "__main__":
    if os.environ.get("ENVIRONMENT", "dev") != "dev":
        raise SystemExit("Refusing to seed demo data outside ENVIRONMENT=dev")
    asyncio.run(seed(os.environ["ABOA_MIGRATION_DATABASE_URL"]))
