"""Store the claim anomaly score next to each decision.

`anomaly_score` is the IsolationForest percentile (0–1); `anomaly_details`
holds the model version, flag, reasons and the feature values that were
scored, so any score can be explained and reproduced later. Both are
nullable: the score is advisory and absent when no model is loaded.

Revision ID: 0006
Revises: 0005
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.models.types import JSONColumn

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("decisions", sa.Column("anomaly_score", sa.Float(), nullable=True))
    op.add_column("decisions", sa.Column("anomaly_details", JSONColumn, nullable=True))


def downgrade() -> None:
    op.drop_column("decisions", "anomaly_details")
    op.drop_column("decisions", "anomaly_score")
