"""
Load researched tags (7-10 per standard) into document_tags.

The input is a JSON list of {iso_reference, tags, summary, department, document_type,
sources, confidence}. For each standard, every current document gets a tag row with
status=ok, the tags in category_02_primary_subject, and search_text rebuilt the same way
the tagging task does, so search treats them like any other tags.

Dry run by default: prints what would change and writes nothing. Pass --apply to write
(back up the database first). Existing tags on those documents are overwritten.

Usage (from the backend directory):
    python scripts/load_standard_tags.py tags.json            # dry run
    python scripts/load_standard_tags.py tags.json --apply
"""

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.database import async_session_factory  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.document_tag import DocumentTag, DocumentTagStatus  # noqa: E402
from app.models.standard import Standard  # noqa: E402
from app.tasks.documents import _CATEGORY_KEYS, _build_search_text  # noqa: E402


def _check(item: dict) -> str | None:
    tags = item.get("tags")
    if not isinstance(tags, list) or not 7 <= len(tags) <= 10:
        return f"needs 7-10 tags, has {len(tags) if isinstance(tags, list) else 0}"
    if len({t.lower() for t in tags}) != len(tags):
        return "duplicate tags"
    if not item.get("summary"):
        return "no summary"
    return None


async def main(path: str, apply: bool) -> None:
    items = json.load(open(path))
    now = datetime.now(timezone.utc)
    counts = {"standards": 0, "documents": 0, "created": 0, "updated": 0, "skipped": 0}
    async with async_session_factory() as db:
        for item in items:
            ref = item.get("iso_reference", "?")
            problem = _check(item)
            if problem:
                print(f"SKIP {ref}: {problem}")
                counts["skipped"] += 1
                continue
            std = (await db.execute(select(Standard).where(Standard.iso_reference == ref))).scalars().first()
            if std is None:
                print(f"SKIP {ref}: no such standard")
                counts["skipped"] += 1
                continue
            docs = (
                await db.execute(
                    select(Document).where(Document.standard_id == std.id, Document.is_current.is_(True))
                )
            ).scalars().all()
            if not docs:
                print(f"SKIP {ref}: no current document")
                counts["skipped"] += 1
                continue
            payload = {
                "document_type": item.get("document_type") or "standard",
                "summary": item["summary"].strip(),
                "department": (item.get("department") or "").strip() or None,
                **{k: [] for k in _CATEGORY_KEYS},
                "category_02_primary_subject": [t.strip() for t in item["tags"]],
            }
            raw = {
                **payload,
                "_meta": {
                    "provider": "web research",
                    "confidence": item.get("confidence"),
                    "sources": item.get("sources", []),
                    "loaded_at": now.isoformat(),
                },
            }
            counts["standards"] += 1
            for doc in docs:
                counts["documents"] += 1
                tag = (
                    await db.execute(select(DocumentTag).where(DocumentTag.document_id == doc.id))
                ).scalar_one_or_none()
                if tag is None:
                    tag = DocumentTag(document_id=doc.id)
                    db.add(tag)
                    counts["created"] += 1
                else:
                    counts["updated"] += 1
                tag.status = DocumentTagStatus.ok
                tag.document_type = payload["document_type"]
                tag.summary = payload["summary"]
                tag.department = payload["department"]
                tag.raw_response = raw
                tag.search_text = _build_search_text(payload)
                tag.error_message = None
                tag.completed_at = now
            print(f"{'LOAD' if apply else 'would load'} {ref}: {len(item['tags'])} tags -> {len(docs)} document(s)")
        if apply:
            await db.commit()
        else:
            await db.rollback()
    mode = "Applied" if apply else "Dry run (nothing written)"
    print(f"{mode}: {counts}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="JSON file with the researched tags")
    ap.add_argument("--apply", action="store_true", help="write to the database (default is a dry run)")
    a = ap.parse_args()
    asyncio.run(main(a.file, a.apply))
