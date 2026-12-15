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
    python scripts/backfill_document_tags.py --limit 5
    python scripts/backfill_document_tags.py --spacing 60
"""

import argparse
import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select

from app.config import settings
from app.core.document_tagging_config import get_active_document_tagging_settings
from app.database import async_session_factory
from app.models.document import Document
from app.models.document_tag import DocumentTag, DocumentTagStatus
from app.services import document_tag_service

STUCK_PENDING_AFTER = timedelta(hours=1)


async def main(dry_run: bool, limit: int | None, spacing: int) -> None:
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
                select(Document, DocumentTag)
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
                .order_by(Document.uploaded_at)
            )
        ).all()

        total_current = len(
            (await db.execute(select(Document.id).where(Document.is_current.is_(True)))).all()
        )
        todo = rows[:limit] if limit else rows
        kinds = {"no tag": 0, "failed": 0, "stuck pending": 0}
        for _, tag in todo:
            kinds["no tag" if tag is None else "failed" if tag.status == DocumentTagStatus.failed else "stuck pending"] += 1

        print(f"{total_current} current documents; {len(rows)} need tagging; this run: {len(todo)} {kinds}")
        if dry_run:
            for doc, tag in todo[:15]:
                state = "no tag" if tag is None else tag.status.value
                print(f"  would tag [{state}] {doc.filename}")
            if len(todo) > 15:
                print(f"  ... and {len(todo) - 15} more")
            print("Dry run: nothing queued.")
            return

        from app.tasks.documents import tag_document

        for i, (doc, tag) in enumerate(todo):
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
    ap.add_argument("--limit", type=int, help="only queue this many documents")
    ap.add_argument("--spacing", type=int, default=None,
                    help="seconds between job starts (default: 5 with Claude, 30 with the external service)")
    a = ap.parse_args()
    spacing = a.spacing if a.spacing is not None else (5 if settings.TAGGING_PROVIDER.strip().lower() == "claude" else 30)
    asyncio.run(main(a.dry_run, a.limit, spacing))
