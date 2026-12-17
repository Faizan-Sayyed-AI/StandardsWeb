"""
Revision summaries: decides which standards get a "what changed" note, generates it
with Gemini and stores it.

A standard is eligible when it has a current document in the library and there is
something to compare it with: an earlier edition of the same standard, or (for an
amendment or corrigendum) the standard it amends.
"""

import re
import uuid

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.gemini_revision import summarize_revision
from app.models.document import Document
from app.models.revision_summary import RevisionSummary
from app.models.standard import Standard

log = structlog.get_logger(__name__)

_YEAR_RE = re.compile(r":((?:19|20)\d{2})")


def edition_year(standard: Standard) -> int | None:
    m = _YEAR_RE.search(standard.iso_reference or "")
    if m:
        return int(m.group(1))
    return standard.published_date.year if standard.published_date else None


_SUPPLEMENT_RE = re.compile(r"/\s*(?:amd|cor|add|dam|dcor)\b", re.I)


def is_supplement(standard: Standard) -> bool:
    """True for an amendment/corrigendum row such as 'ISO 25539-1:2003/AMD 1:2005'."""
    return bool(_SUPPLEMENT_RE.search(standard.iso_reference or ""))


def _kind_for(standard: Standard) -> str:
    return "corrigendum" if re.search(r"\bcor", standard.iso_reference or "", re.I) else "amendment"


async def has_current_document(db: AsyncSession, standard_id: uuid.UUID) -> bool:
    row = await db.execute(
        select(Document.id).where(Document.standard_id == standard_id, Document.is_current.is_(True)).limit(1)
    )
    return row.scalar_one_or_none() is not None


async def find_comparison(db: AsyncSession, standard: Standard) -> tuple[str, Standard] | None:
    """(kind, the document it is compared with), or None when there is nothing to compare."""
    if standard.parent_standard_id is not None:
        parent = await db.get(Standard, standard.parent_standard_id)
        return (_kind_for(standard), parent) if parent else None
    year = edition_year(standard)
    if is_supplement(standard) or not standard.base_reference or year is None:
        return None
    rows = (
        await db.execute(
            select(Standard).where(
                Standard.base_reference == standard.base_reference,
                Standard.parent_standard_id.is_(None),
                Standard.id != standard.id,
            )
        )
    ).scalars().all()
    earlier = [(edition_year(s), s) for s in rows if not is_supplement(s)]
    earlier = [(y, s) for y, s in earlier if y is not None and y < year]
    if not earlier:
        return None
    return "edition", max(earlier, key=lambda t: t[0])[1]


async def get_ready_summary(db: AsyncSession, standard_id: uuid.UUID) -> RevisionSummary | None:
    return (
        await db.execute(
            select(RevisionSummary).where(
                RevisionSummary.standard_id == standard_id, RevisionSummary.status == "ready"
            )
        )
    ).scalar_one_or_none()


async def generate_summary(db: AsyncSession, standard_id: uuid.UUID, *, force: bool = False) -> str:
    """
    Create (or refresh) the summary for one standard. Returns one of:
    "ready", "unavailable", "exists", "skipped:<reason>".
    Errors from Gemini propagate so the Celery task can retry.
    """
    standard = await db.get(Standard, standard_id)
    if standard is None:
        return "skipped:no such standard"
    if not settings.GEMINI_API_KEY:
        return "skipped:GEMINI_API_KEY not set"
    existing = (
        await db.execute(select(RevisionSummary).where(RevisionSummary.standard_id == standard_id))
    ).scalar_one_or_none()
    if existing is not None and not force:
        return "exists"
    if not await has_current_document(db, standard_id):
        return "skipped:no document in the library"
    comparison = await find_comparison(db, standard)
    if comparison is None:
        return "skipped:nothing to compare with"
    kind, previous = comparison

    result = await summarize_revision(
        kind=kind,
        reference=standard.iso_reference,
        title=standard.title,
        previous_reference=previous.iso_reference,
        previous_title=previous.title,
        api_key=settings.GEMINI_API_KEY,
        model=settings.TAGGING_GEMINI_MODEL,
    )
    status = "ready" if result else "unavailable"
    if existing is None:
        existing = RevisionSummary(standard_id=standard_id)
        db.add(existing)
    existing.kind = kind
    existing.compared_to_reference = previous.iso_reference
    existing.status = status
    existing.summary = result["summary"] if result else None
    existing.changes = result["changes"] if result else []
    await db.commit()
    log.info("revision_summary_stored", standard=standard.iso_reference, status=status, kind=kind)
    return status
