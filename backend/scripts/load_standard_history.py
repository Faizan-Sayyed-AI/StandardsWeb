"""
Load researched lifecycle events (publication, confirmation, amendments, withdrawal,
replacement) into standard_history, dated by when they really happened.

The input is a JSON list of {iso_reference, confidence, events:[{date, date_precision,
milestone, label, detail, related_reference, source_url}]}. Each event becomes one
history row with source "system",
so the timeline can tell it apart from entries the app detected itself (it has a
"milestone" in new_value and no old_value). created_at is the stage date; the time
the row was loaded is kept in new_value["fetched_at"].

Safe to re-run: an event already loaded (same standard, milestone, date and label) is
skipped. Dry run by default; pass --apply to write.

Usage (from the backend directory):
    python scripts/load_standard_history.py history.json            # dry run
    python scripts/load_standard_history.py history.json --apply
"""

import argparse
import asyncio
import json
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.database import async_session_factory  # noqa: E402
from app.models.standard import Standard  # noqa: E402
from app.models.standard_history import EventSource, EventType, StandardHistory  # noqa: E402

# Researched milestone -> the stored event type.
MILESTONES = {
    "edition_published": EventType.new,
    "confirmed": EventType.updated,
    "amended": EventType.amended,
    "corrected": EventType.amended,
    "under_revision": EventType.updated,
    "withdrawn": EventType.withdrawn,
    "replaced": EventType.replaced,
}
PRECISIONS = ("day", "month", "year")


def _check(ev: dict) -> str | None:
    if ev.get("milestone") not in MILESTONES:
        return f"unknown milestone {ev.get('milestone')!r}"
    if ev.get("date_precision") not in PRECISIONS:
        return f"bad date_precision {ev.get('date_precision')!r}"
    try:
        d = date.fromisoformat(str(ev.get("date")))
    except ValueError:
        return f"bad date {ev.get('date')!r}"
    if d > date.today():
        return f"date in the future {d}"
    if d.year < 1900:
        return f"implausible date {d}"
    label = str(ev.get("label") or "").strip()
    if not label or len(label) > 60:
        return "label missing or too long"
    if len(str(ev.get("detail") or "")) > 200:
        return "detail too long"
    if not str(ev.get("source_url") or "").startswith(("http://", "https://")):
        return "no source url"
    return None


async def main(path: str, apply: bool) -> None:
    items = json.load(open(path))
    counts = {"standards": 0, "to_add": 0, "already_there": 0, "rejected": 0, "no_standard": 0}
    # created_at holds the stage date (so rows sort by when things happened); this is when we loaded them.
    fetched_at = datetime.now(timezone.utc).isoformat()
    async with async_session_factory() as db:
        for item in items:
            ref = item.get("iso_reference", "?")
            events = item.get("events") or []
            if not events:
                continue
            std = (await db.execute(select(Standard).where(Standard.iso_reference == ref))).scalars().first()
            if std is None:
                print(f"SKIP {ref}: no such standard")
                counts["no_standard"] += 1
                continue
            existing = {
                (h.new_value.get("milestone"), h.new_value.get("date"), h.new_value.get("label"))
                for h in (
                    await db.execute(select(StandardHistory).where(StandardHistory.standard_id == std.id))
                ).scalars()
                if isinstance(h.new_value, dict) and h.new_value.get("milestone")
            }
            added = 0
            for ev in events:
                problem = _check(ev)
                if problem:
                    print(f"REJECT {ref}: {problem}: {ev.get('label')!r}")
                    counts["rejected"] += 1
                    continue
                key = (ev["milestone"], ev["date"], ev["label"].strip())
                if key in existing:
                    counts["already_there"] += 1
                    continue
                existing.add(key)
                added += 1
                counts["to_add"] += 1
                if apply:
                    db.add(
                        StandardHistory(
                            standard_id=std.id,
                            event_type=MILESTONES[ev["milestone"]],
                            old_value=None,
                            new_value={
                                "iso_reference": std.iso_reference,
                                "milestone": ev["milestone"],
                                "label": ev["label"].strip(),
                                "detail": (ev.get("detail") or "").strip(),
                                "date": ev["date"],
                                "date_precision": ev["date_precision"],
                                "related_reference": (ev.get("related_reference") or "").strip(),
                                "source_url": ev["source_url"],
                                "fetched_at": fetched_at,
                            },
                            source=EventSource.system,
                            notes=None,
                            created_at=datetime.combine(date.fromisoformat(ev["date"]), time(12, 0), tzinfo=timezone.utc),
                        )
                    )
            if added:
                counts["standards"] += 1
                print(f"{'ADD ' if apply else 'would add '}{added:2d} event(s)  {ref}")
        if apply:
            await db.commit()
    print(("APPLIED " if apply else "DRY RUN ") + json.dumps(counts))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    asyncio.run(main(a.path, a.apply))
