"""AI layer: chunk embeddings at EMBEDDING_DIM with an HNSW index

Sets ``chunks.embedding`` to ``vector(EMBEDDING_DIM)`` (default 768, the
gemini-embedding-001 width this deployment asks for) and adds an HNSW index
for cosine distance (pgvector >= 0.5.0; HNSW indexes ``vector`` columns of up
to 2,000 dimensions).

Vectors of another width cannot be cast, so when the width changes the
existing embeddings are set to NULL. They are derived data: the re-embed job
(``python -m app.cli reembed``, Procrastinate task docmate.reembed_chunks)
fills them again from ``chunks.text``. Narrative retrieval skips NULL
embeddings meanwhile, and structured facts never depend on them.

Revision ID: 0007_ai_layer
Revises: 0005_hospital_visits_queue
Create Date: 2026-12-22 18:00:00
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0007_ai_layer"
down_revision: Union[str, Sequence[str], None] = "0005_hospital_visits_queue"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX = "ix_chunks_embedding_hnsw"
PREVIOUS_DIM = 1536  # width created by 0001_initial


def _target_dim() -> int:
    from app.core.config import settings

    dim = int(settings.embedding_dim)
    if not 1 <= dim <= 2000:
        raise RuntimeError("EMBEDDING_DIM must be between 1 and 2000 for an HNSW index on vector")
    return dim


def _current_type(conn) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid = 'chunks'::regclass AND attname = 'embedding' AND NOT attisdropped"
        )
    ).scalar()


def _set_dim(conn, dim: int) -> None:
    if _current_type(conn) != f"vector({dim})":
        op.execute(f"ALTER TABLE chunks ALTER COLUMN embedding TYPE vector({dim}) USING NULL")


def upgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return
    _set_dim(conn, _target_dim())
    op.create_index(
        INDEX,
        "chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return
    op.drop_index(INDEX, table_name="chunks")
    _set_dim(conn, PREVIOUS_DIM)
