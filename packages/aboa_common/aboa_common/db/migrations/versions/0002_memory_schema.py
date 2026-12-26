"""Memory schema: knowledge base chunks, episodes, long-term facts (pgvector).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-26

Mirrors LLD section 2.2 (Memory). Requires the pgvector extension.
"""

from collections.abc import Sequence

from alembic import op

from aboa_common.db.sqlscript import execute_script

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ["kb_documents", "kb_chunks", "episodes", "memory_facts"]
PREDICATE = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE kb_documents (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  title TEXT NOT NULL, source_uri TEXT NOT NULL, mime TEXT,
  version INT NOT NULL DEFAULT 1, checksum TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','indexed','failed')),
  tags TEXT[] NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE kb_chunks (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  document_id UUID NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
  ordinal INT NOT NULL,
  content TEXT NOT NULL,
  content_tsv TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
  embedding VECTOR(1024) NOT NULL,
  metadata JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX ix_kb_chunks_embedding ON kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ix_kb_chunks_tsv ON kb_chunks USING gin (content_tsv);

CREATE TABLE episodes (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  workflow_id UUID REFERENCES workflows(id),
  customer_id UUID REFERENCES customers(id),
  summary TEXT NOT NULL,
  actions JSONB NOT NULL,
  outcome TEXT NOT NULL,
  feedback JSONB,
  embedding VECTOR(1024),
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_episodes_embedding ON episodes USING hnsw (embedding vector_cosine_ops);

CREATE TABLE memory_facts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  customer_id UUID NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  category TEXT NOT NULL,
  fact TEXT NOT NULL,
  confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  source JSONB NOT NULL,
  valid_from TIMESTAMPTZ NOT NULL DEFAULT now(),
  valid_to TIMESTAMPTZ,
  superseded_by UUID REFERENCES memory_facts(id),
  embedding VECTOR(1024)
);
CREATE INDEX ix_memory_facts_current ON memory_facts (tenant_id, customer_id)
  WHERE valid_to IS NULL;
"""


def upgrade() -> None:
    execute_script(SCHEMA)
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {t} USING ({PREDICATE}) WITH CHECK ({PREDICATE})"
        )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(TABLES)} TO aboa_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS memory_facts, episodes, kb_chunks, kb_documents CASCADE")
