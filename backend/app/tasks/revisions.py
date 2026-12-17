"""Celery task: build the "what changed" summary for one standard in the background."""

import asyncio
import uuid

import httpx
import structlog

from app.celery_app import celery
from app.core.claude_tagger import PermanentTaggingError

log = structlog.get_logger(__name__)


async def _run(standard_id: str, force: bool) -> str:
    from app.database import async_session_factory
    from app.services import revision_service

    async with async_session_factory() as db:
        return await revision_service.generate_summary(db, uuid.UUID(standard_id), force=force)


@celery.task(
    bind=True,
    name="app.tasks.revisions.generate_revision_summary",
    queue="documents",
    max_retries=3,
    default_retry_delay=60,
)
def generate_revision_summary(self, standard_id: str, force: bool = False) -> str:
    try:
        return asyncio.run(_run(standard_id, force))
    except PermanentTaggingError as exc:
        log.error("revision_summary_permanent_failure", standard_id=standard_id, error=str(exc))
        return f"failed:{exc}"
    except (httpx.HTTPError, RuntimeError) as exc:
        if self.request.retries >= self.max_retries:
            log.error("revision_summary_gave_up", standard_id=standard_id, error=str(exc))
            return "failed:retries exhausted"
        raise self.retry(exc=exc)
