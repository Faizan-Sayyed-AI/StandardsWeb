"""
Build or load "Revision Summary" rows.

  python scripts/generate_revision_summaries.py --refs "ISO 10993-1:2025" "ISO 25539-1:2017"
  python scripts/generate_revision_summaries.py --all               # every eligible standard without one
  python scripts/generate_revision_summaries.py --all --dry-run     # list who is eligible, call nothing
  python scripts/generate_revision_summaries.py --from-json reviewed.json
      reviewed.json: {"ISO 10993-1:2025": {"summary": "...", "changes": [{"location","topic","change","detail"}]}}
      Stores hand-checked content as-is (after the same trimming/validation) instead of asking Gemini.

Add --force to replace summaries that already exist. Run from the backend directory
so the app settings (and GEMINI_API_KEY) are read from its .env.
"""

import argparse
import asyncio
import json

import httpx
from sqlalchemy import select


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refs", nargs="*", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--from-json")
    ap.add_argument("--no-document-check", action="store_true", help="with --from-json: load even if the standard has no PDF")
    args = ap.parse_args()

    from app.core.gemini_revision import normalize
    from app.database import async_session_factory
    from app.models.revision_summary import RevisionSummary
    from app.models.standard import Standard
    from app.services import revision_service

    reviewed = json.load(open(args.from_json)) if args.from_json else {}
    async with async_session_factory() as db:
        if args.from_json:
            refs = list(reviewed)
        elif args.refs:
            refs = args.refs
        elif args.all:
            refs = list((await db.execute(select(Standard.iso_reference).order_by(Standard.iso_reference))).scalars())
        else:
            ap.error("give --refs, --all or --from-json")
        done = 0
        for ref in refs:
            std = (await db.execute(select(Standard).where(Standard.iso_reference == ref))).scalar_one_or_none()
            if std is None:
                print(f"  ??  {ref}: no such standard")
                continue
            has_doc = args.no_document_check or await revision_service.has_current_document(db, std.id)
            cmp_ = await revision_service.find_comparison(db, std) if has_doc else None
            if cmp_ is None:
                if not args.all:
                    print(f"  --  {ref}: no document, or nothing to compare with")
                continue
            kind, prev = cmp_
            if args.dry_run:
                print(f"  ok  {ref}  ({kind} of {prev.iso_reference})")
                continue
            if args.from_json:
                result = normalize({"known": True, **reviewed[ref]})
                if result is None:
                    print(f"  !!  {ref}: reviewed content is empty")
                    continue
                row = (await db.execute(select(RevisionSummary).where(RevisionSummary.standard_id == std.id))).scalar_one_or_none()
                if row is None:
                    row = RevisionSummary(standard_id=std.id)
                    db.add(row)
                row.kind, row.compared_to_reference, row.status = kind, prev.iso_reference, "ready"
                row.summary, row.changes = result["summary"], result["changes"]
                await db.commit()
                status = "ready (reviewed)"
            else:
                for attempt in range(1, 6):  # Gemini answers 503/429 now and then; wait and retry
                    try:
                        status = await revision_service.generate_summary(db, std.id, force=args.force)
                        break
                    except httpx.HTTPStatusError as exc:
                        if attempt == 5:
                            status = f"failed {exc.response.status_code}"
                        else:
                            await asyncio.sleep(15 * attempt)
            print(f"  {status:<18} {ref}  <- {prev.iso_reference}")
            done += 1
        print(f"{done} processed")


if __name__ == "__main__":
    asyncio.run(main())
