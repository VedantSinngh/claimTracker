"""Store handbook chunk texts in the database.

The FAISS index lives on local disk, which is ephemeral on Render and most
PaaS hosts. With the chunks in `handbook_versions.chunks`, RAGService can
rebuild the index after a restart instead of failing every RAG check.

Revision ID: 0005
Revises: 0004
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.models.types import JSONColumn

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("handbook_versions", sa.Column("chunks", JSONColumn, nullable=True))


def downgrade() -> None:
    op.drop_column("handbook_versions", "chunks")
