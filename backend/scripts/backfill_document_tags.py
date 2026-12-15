"""
Run AI tagging for every uploaded document that has no usable tag yet.

Picks up current (non-deleted) documents that have
  * no document_tags row (uploaded before tagging existed),
  * a failed tag, or
  * a tag stuck in "pending" for over an hour,
and queues the normal tag_document task for each. Documents already tagged
("ok") are never touched, and results land in document_tags exactly as for a
fresh upload (summary, categories, search_text), so search picks them up.

Jobs are staggered instead of queued all at once (the external service is slow
and Claude has rate limits). Works with either TAGGING_PROVIDER.

    python scripts/backfill_document_tags.py --dry-run
    python scripts/backfill_document_tags.py --now --limit 3     # tag 3 right here, no queue
    python scripts/backfill_document_tags.py --now               # tag everything right here
    python scripts/backfill_document_tags.py --limit 5           # queue 5 for the Celery worker

--now runs the tagging in this process (no Celery, no waiting): it goes through the
standards in order, prints each result, and stores the tags in the database.
Without it, jobs are queued for the worker, one every --spacing seconds.
"""

import argparse
import asyncio
import time
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import and_, or_, select

from app.config import settings
from app.core.document_tagging_config import get_active_document_tagging_settings
from app.database import async_session_factory
from app.models.document import Document
from app.models.document_tag import DocumentTag, DocumentTagStatus
from app.models.standard import Standard
from app.services import document_tag_service

STUCK_PENDING_AFTER = timedelta(hours=1)


async def _run_now(db, todo, workers: int) -> None:
    """Tag the documents in this process, a few at a time, printing each result."""
    from app.core.claude_tagger import PermanentTaggingError
    from app.tasks.documents import _mark_tagging_permanently_failed, _tag_document_async

    total = len(todo)
    counts = {"ok": 0, "failed": 0}
    started = time.monotonic()
    sem = asyncio.Semaphore(workers)
    done = 0

    # Mark everything pending up front, so a stopped run leaves a truthful state.
    for doc, tag, _ref in todo:
        if tag is None:
            await document_tag_service.create_pending_tag(doc.id, db)
        else:
            await document_tag_service.reset_tag_to_pending(doc.id, db)
    await db.commit()

    async def one(doc, ref: str) -> None:
        nonlocal done
        error = None
        async with sem:
            for attempt in range(3):
                try:
                    out = await _tag_document_async(str(doc.id))
                    if out.get("status") not in ("ok",):
                        error = out.get("reason") or str(out)
                    else:
                        error = None
                    break
                except PermanentTaggingError as exc:
                    error = str(exc)
                    await _mark_tagging_permanently_failed(str(doc.id), error)
                    break
                except Exception as exc:  # noqa: BLE001
                    error = str(exc) or type(exc).__name__
                    missing_file = isinstance(exc, FileNotFoundError) or (
                        isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (403, 404)
                    )
                    if missing_file:
                        error = f"The document's file is missing from storage ({error[:60]})"
                        await _mark_tagging_permanently_failed(str(doc.id), error)
                        break
                    # transient: back off and retry twice
                    if attempt < 2:
                        await asyncio.sleep(20 * (attempt + 1))
                        continue
                    await _mark_tagging_permanently_failed(str(doc.id), error)
        done += 1
        counts["failed" if error else "ok"] += 1
        status = f"FAILED: {error[:90]}" if error else "ok"
        print(f"[{done}/{total}] {ref}  ({doc.filename[:50]})  {status}", flush=True)

    await asyncio.gather(*(one(doc, ref) for doc, _tag, ref in todo))
    mins = (time.monotonic() - started) / 60
    print(f"Done in {mins:.1f} min: {counts['ok']} tagged, {counts['failed']} failed.")


async def main(dry_run: bool, limit: int | None, spacing: int, now: bool = False, workers: int = 3) -> None:
    async with async_session_factory() as db:
        if settings.TAGGING_PROVIDER.strip().lower() == "claude":
            if not settings.ANTHROPIC_API_KEY:
                raise SystemExit("TAGGING_PROVIDER=claude but ANTHROPIC_API_KEY is not set.")
            print(f"Provider: Claude ({settings.TAGGING_CLAUDE_MODEL})")
        else:
            cfg = await get_active_document_tagging_settings(db)
            if not cfg.get("DOCUMENT_TAGGING_URL"):
                raise SystemExit("Document tagging is not configured (DOCUMENT_TAGGING_URL is empty).")
            print("Provider: external tagging service")

        stuck_before = datetime.now(timezone.utc) - STUCK_PENDING_AFTER
        rows = (
            await db.execute(
                select(Document, DocumentTag, Standard.iso_reference)
                .join(Standard, Standard.id == Document.standard_id)
                .outerjoin(DocumentTag, DocumentTag.document_id == Document.id)
                .where(
                    Document.is_current.is_(True),
                    or_(
                        DocumentTag.id.is_(None),
                        DocumentTag.status == DocumentTagStatus.failed,
                        and_(
                            DocumentTag.status == DocumentTagStatus.pending,
                            DocumentTag.requested_at < stuck_before,
                        ),
                    ),
                )
                .order_by(Standard.iso_reference, Document.uploaded_at)
            )
        ).all()

        total_current = len(
            (await db.execute(select(Document.id).where(Document.is_current.is_(True)))).all()
        )
        todo = rows[:limit] if limit else rows
        kinds = {"no tag": 0, "failed": 0, "stuck pending": 0}
        for _, tag, _ref in todo:
            kinds["no tag" if tag is None else "failed" if tag.status == DocumentTagStatus.failed else "stuck pending"] += 1

        print(f"{total_current} current documents; {len(rows)} need tagging; this run: {len(todo)} {kinds}")
        if dry_run:
            for doc, tag, ref in todo[:15]:
                state = "no tag" if tag is None else tag.status.value
                print(f"  would tag [{state}] {ref}  ({doc.filename})")
            if len(todo) > 15:
                print(f"  ... and {len(todo) - 15} more")
            print("Dry run: nothing queued.")
            return

        if now:
            await _run_now(db, todo, workers)
            return

        from app.tasks.documents import tag_document

        for i, (doc, tag, _ref) in enumerate(todo):
            if tag is None:
                await document_tag_service.create_pending_tag(doc.id, db)
            else:
                await document_tag_service.reset_tag_to_pending(doc.id, db)
            await db.commit()  # the row must be pending before the worker can pick it up
            tag_document.apply_async(args=[str(doc.id)], countdown=i * spacing)
        print(f"Queued {len(todo)} documents, one every {spacing}s "
              f"(about {len(todo) * spacing // 60} min to start them all).")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="list what would be tagged, queue nothing")
    ap.add_argument("--now", action="store_true",
                    help="tag the documents right here instead of queueing them for the Celery worker")
    ap.add_argument("--workers", type=int, default=3, help="documents tagged at once with --now (default 3)")
    ap.add_argument("--limit", type=int, help="only handle this many documents")
    ap.add_argument("--spacing", type=int, default=None,
                    help="seconds between job starts (default: 5 with Claude, 30 with the external service)")
    a = ap.parse_args()
    spacing = a.spacing if a.spacing is not None else (5 if settings.TAGGING_PROVIDER.strip().lower() == "claude" else 30)
    asyncio.run(main(a.dry_run, a.limit, spacing, a.now, a.workers))
