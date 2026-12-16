"""CRM service site (admin API v1.12): settings row, pages per language, change journal.

Revision ID: 0018_crm_site
Revises: 0017_subscription_will_renew
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018_crm_site"
down_revision: str | None = "0017_subscription_will_renew"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "crm_site",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("app_name", sa.Text(), nullable=False),
        sa.Column("support_email", sa.Text(), nullable=False),
        sa.Column("default_language", sa.Text(), nullable=False),
        sa.Column("languages", postgresql.JSONB(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("id = 1", name="ck_crm_site_singleton"),
    )
    op.create_table(
        "crm_site_pages",
        sa.Column("page", sa.Text(), primary_key=True),
        sa.Column("lang", sa.Text(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "page IN ('home', 'privacy', 'terms', 'support')", name="ck_crm_site_pages_page"
        ),
    )
    op.create_table(
        "crm_site_changes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )


def downgrade() -> None:
    # Lossy: the published site and its change journal are dropped.
    op.drop_table("crm_site_changes")
    op.drop_table("crm_site_pages")
    op.drop_table("crm_site")
