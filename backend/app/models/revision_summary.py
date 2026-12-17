"""
ORM model: standard_revision_summaries table.

One row per standard (edition, amendment or corrigendum) describing what it changed
compared with what came before it: a one-line summary plus a short list of the
clauses and annexes affected. Filled in the background; the detail page shows a
"Revision Summary" tab only when a row with status "ready" exists.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import AsyncBase


class RevisionSummary(AsyncBase):
    __tablename__ = "standard_revision_summaries"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    standard_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("standards.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    # "edition" | "amendment" | "corrigendum"
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    compared_to_reference: Mapped[str] = mapped_column(String(100), nullable=False)
    # "ready" (shown) | "unavailable" (nothing reliable to say; not shown, not retried)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ready")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # [{"location": "Annex B", "topic": "...", "change": "new|revised|removed|clarified", "detail": "..."}]
    changes: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
