"""add subscriptions.will_renew (nullable) for auto-renew intent

Revision ID: 0016_subscription_will_renew
Revises: 0015_dialog_mode
Create Date: 2026-08-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0016_subscription_will_renew"
down_revision: str | None = "0015_dialog_mode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "subscriptions",
        sa.Column("will_renew", sa.Boolean(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("subscriptions", "will_renew")
