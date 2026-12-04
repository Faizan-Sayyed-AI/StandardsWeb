"""Add astm_work_items.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-30

ASTM work items (drafts) that revise a standard already in the library. Purely
additive; nothing writes here unless ASTM alert ingest is enabled.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: Union[str, None] = "0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "astm_work_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("wk_number", sa.String(20), nullable=False),
        sa.Column("target_designation", sa.String(100), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("standard_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("digest_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("wk_number", name="uq_astm_work_items_wk_number"),
        sa.ForeignKeyConstraint(["standard_id"], ["standards.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["digest_run_id"], ["email_digest_runs.id"], ondelete="SET NULL"),
    )


def downgrade() -> None:
    op.drop_table("astm_work_items")
