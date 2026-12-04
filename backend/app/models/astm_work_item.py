"""ORM model: astm_work_items — ASTM drafts that revise a standard we hold.

Only work items whose target standard is already in the library are stored.
standard_id points at the held edition; digest_run_id is NULL until the item has
been included in a digest.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import AsyncBase


class AstmWorkItem(AsyncBase):
    __tablename__ = "astm_work_items"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    wk_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    target_designation: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    standard_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("standards.id", ondelete="SET NULL"), nullable=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    digest_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("email_digest_runs.id", ondelete="SET NULL"), nullable=True
    )
