"""Notifications become alerts.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-15

The in-app notification feed is replaced by alerts: something happened to a standard
we have purchased (withdrawn, replaced, revised, amended, status change). This clears
the old in-app rows that are not alerts under that definition and re-grades the rest
(withdrawn/replaced = critical, others = warning). Data only; no schema change.
Downgrade cannot restore deleted rows.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0017"
down_revision: Union[str, None] = "0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM notifications
        WHERE event_type::text NOT IN ('withdrawn', 'replaced', 'updated', 'amended', 'status_change')
           OR related_standard_id IS NULL
           OR related_standard_id NOT IN (SELECT id FROM standards WHERE is_purchased)
        """
    )
    op.execute(
        """
        UPDATE notifications
        SET severity = CASE WHEN event_type::text IN ('withdrawn', 'replaced')
                            THEN 'critical'::notification_severity_enum
                            ELSE 'warning'::notification_severity_enum END
        """
    )


def downgrade() -> None:
    pass
