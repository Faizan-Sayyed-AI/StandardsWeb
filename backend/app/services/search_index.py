"""
Process-local BM25 index over the standards library.

Built from standards (reference, title, committee) plus each standard's
document tags (AI summary and keywords). The index is cached per worker process
and rebuilt only when a cheap fingerprint of the source data changes, so every
search costs one small aggregate query, and edits made through any worker are
picked up by all of them on their next search.
"""

import asyncio
import time
import uuid

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.bm25 import BM25Index
from app.models.document import Document
from app.models.document_tag import DocumentTag
from app.models.standard import Standard

log = structlog.get_logger(__name__)

# Safety net in case a change slips past the fingerprint (e.g. a tag rewritten
# without its completion time moving): never serve an index older than this.
MAX_AGE_SECONDS = 300

_cache: dict = {"fingerprint": None, "built_at": 0.0, "index": None}
_lock = asyncio.Lock()


async def _fingerprint(db: AsyncSession) -> tuple:
    stds = (await db.execute(select(func.count(Standard.id), func.max(Standard.updated_at)))).one()
    tags = (
        await db.execute(
            select(func.count(DocumentTag.id), func.max(DocumentTag.completed_at)).where(
                DocumentTag.search_text.is_not(None)
            )
        )
    ).one()
    return (stds[0], stds[1], tags[0], tags[1])


async def _build(db: AsyncSession) -> BM25Index:
    started = time.perf_counter()
    tag_rows = await db.execute(
        select(Document.standard_id, func.string_agg(DocumentTag.search_text, " "))
        .join(DocumentTag, DocumentTag.document_id == Document.id)
        .where(DocumentTag.search_text.is_not(None))
        .group_by(Document.standard_id)
    )
    tags = {sid: text for sid, text in tag_rows.all()}

    std_rows = await db.execute(
        select(Standard.id, Standard.iso_reference, Standard.title, Standard.tc_committee)
    )
    records = [
        {
            "key": str(sid),
            "reference": ref,
            "title": title,
            "committee": committee or "",
            "tags": tags.get(sid, ""),
        }
        for sid, ref, title, committee in std_rows.all()
    ]
    index = BM25Index.build(records)
    log.info("search_index_built", documents=len(records), ms=round((time.perf_counter() - started) * 1000))
    return index


async def get_index(db: AsyncSession) -> BM25Index:
    fingerprint = await _fingerprint(db)
    fresh = (
        _cache["index"] is not None
        and _cache["fingerprint"] == fingerprint
        and time.monotonic() - _cache["built_at"] < MAX_AGE_SECONDS
    )
    if fresh:
        return _cache["index"]
    async with _lock:
        # Another request may have rebuilt while we waited.
        if (
            _cache["index"] is not None
            and _cache["fingerprint"] == fingerprint
            and time.monotonic() - _cache["built_at"] < MAX_AGE_SECONDS
        ):
            return _cache["index"]
        _cache["index"] = await _build(db)
        _cache["fingerprint"] = fingerprint
        _cache["built_at"] = time.monotonic()
        return _cache["index"]


async def ranked_standard_ids(db: AsyncSession, query: str) -> list[uuid.UUID]:
    """Matching standard ids, best BM25 match first."""
    index = await get_index(db)
    return [uuid.UUID(key) for key, _ in index.search(query)]
