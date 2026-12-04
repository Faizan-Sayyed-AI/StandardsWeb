"""
Ingest ASTM Standards Tracker alert emails.

  ingest_alert_email()   one raw RFC-822 message -> new/updated ASTM standards
  verify_sender()        pure: is this really from ASTM (From + SPF/DKIM/DMARC)

Rules:
  * A message is processed once (processed_emails.message_id is UNIQUE).
  * Only mail from ASTM_ALERT_SENDER that passes authentication is trusted.
  * Family not in the library          -> new record (event "new").
  * Family held, newer edition         -> a NEW record for that edition (event "updated").
    The held edition and its documents are never renamed or overwritten.
  * Same designation, or older edition -> skipped.
  * Work items are stored only when they revise a standard already held.
  * Notifications go through send_bulk_notification, so digest mode applies.
"""

import email
import hashlib
import re
import uuid
from collections import defaultdict
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import quote

import structlog
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.astm_alert_parser import (
    AstmEntry,
    WorkItem,
    base_key,
    designation_year,
    html_to_text,
    parse_alert_text,
)
from app.models.astm_work_item import AstmWorkItem
from app.models.processed_email import ProcessedEmail
from app.models.standard import Standard, StandardStatus
from app.models.standard_history import EventSource, EventType, StandardHistory

log = structlog.get_logger(__name__)

STANDARDS_BODY = "ASTM"


def standard_url(entry: AstmEntry) -> str:
    """Stable ASTM search URL. The email's own links are per-subscriber SendGrid trackers."""
    return "https://www.astm.org/search/fullsite-search.html?query=" + quote(entry.base_reference)


def _domain_ok(value: str) -> bool:
    return value.lower().rstrip(">").endswith("astm.org")


def verify_sender(msg: EmailMessage, *, expected_sender: str, require_auth: bool) -> tuple[bool, str]:
    addr = parseaddr(str(msg.get("From", "")))[1].lower()
    if addr != expected_sender.lower():
        return False, f"unexpected sender {addr or '(none)'}"
    if not require_auth:
        return True, "ok"
    results = " ".join(str(h) for h in msg.get_all("Authentication-Results", [])).lower()
    if not results:
        return False, "no Authentication-Results header"
    dkim = re.search(r"dkim=pass[^;]*header\.(?:d|i)=@?([\w.\-]+)", results)
    spf = re.search(r"spf=pass[^;]*smtp\.mailfrom=(?:[^@;\s]*@)?([\w.\-]+)", results)
    dmarc = re.search(r"dmarc=pass[^;]*header\.from=([\w.\-]+)", results)
    if any(m and _domain_ok(m.group(1)) for m in (dkim, spf, dmarc)):
        return True, "ok"
    return False, "SPF/DKIM/DMARC did not pass for astm.org"


def extract_body_text(msg: EmailMessage) -> str:
    html = msg.get_body(preferencelist=("html",))
    if html is not None:
        return html_to_text(html.get_content())
    plain = msg.get_body(preferencelist=("plain",))
    return plain.get_content() if plain is not None else ""


async def _load_held(db: AsyncSession) -> dict[str, list[Standard]]:
    """Every ASTM / ISO-ASTM record we hold, grouped by family key."""
    rows = (
        await db.execute(
            select(Standard).where(
                or_(Standard.iso_reference.ilike("ASTM %"), Standard.iso_reference.ilike("ISO/ASTM %"))
            )
        )
    ).scalars().all()
    held: dict[str, list[Standard]] = defaultdict(list)
    for s in rows:
        held[base_key(s.iso_reference)].append(s)
    return held


def _edition_key(reference: str) -> tuple[int, int]:
    return designation_year(reference)[0]


async def _apply_entry(
    db: AsyncSession, entry: AstmEntry, held: dict[str, list[Standard]]
) -> tuple[str, uuid.UUID | None]:
    """Return ("new" | "updated" | "skipped", standard_id)."""
    family = held.get(entry.base_reference, [])
    if any(s.iso_reference == entry.iso_reference for s in family):
        return "skipped", None

    latest = max(family, key=lambda s: _edition_key(s.iso_reference), default=None)
    if latest is not None and _edition_key(entry.designation) <= _edition_key(latest.iso_reference):
        return "skipped", None  # incoming edition is not newer than one we hold

    standard = Standard(
        iso_reference=entry.iso_reference,
        title=entry.title,
        standards_body=STANDARDS_BODY,
        edition=entry.edition,
        tc_committee=entry.committee,
        status=StandardStatus.active,
        external_url=standard_url(entry),
        base_reference=entry.base_reference,
    )
    db.add(standard)
    await db.flush()

    is_revision = latest is not None
    db.add(
        StandardHistory(
            standard_id=standard.id,
            event_type=EventType.updated if is_revision else EventType.new,
            old_value={"previous_edition": latest.iso_reference} if is_revision else None,
            new_value={
                "iso_reference": standard.iso_reference,
                "title": standard.title,
                "edition": standard.edition,
                "tc_committee": standard.tc_committee,
                "status": standard.status.value,
            },
            source=EventSource.system,
            notes="From ASTM Standards Tracker alert",
        )
    )
    held[entry.base_reference].append(standard)
    return ("updated" if is_revision else "new"), standard.id


async def _store_work_items(
    db: AsyncSession, items: list[WorkItem], held: dict[str, list[Standard]]
) -> int:
    """Store work items that revise a standard we hold. Returns how many were new."""
    stored = 0
    for item in items:
        if item.kind != "revision":
            continue
        family = held.get(base_key(item.target_designation))
        if not family:
            continue  # not about anything we hold
        target = max(family, key=lambda s: _edition_key(s.iso_reference))
        result = await db.execute(
            pg_insert(AstmWorkItem)
            .values(
                wk_number=item.wk_number,
                target_designation=item.target_designation,
                title=item.title,
                standard_id=target.id,
            )
            .on_conflict_do_nothing(index_elements=["wk_number"])
            .returning(AstmWorkItem.id)
        )
        if result.scalar_one_or_none() is not None:
            stored += 1
    return stored


async def ingest_alert_email(db: AsyncSession, raw: bytes) -> dict:
    """Process one message. Commits. Returns a summary incl. notifications to send."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    message_id = (str(msg.get("Message-ID", "")).strip() or "sha256:" + hashlib.sha256(raw).hexdigest())[:512]

    seen = await db.execute(select(ProcessedEmail.id).where(ProcessedEmail.message_id == message_id))
    if seen.scalar_one_or_none() is not None:
        return {"status": "duplicate", "notify": []}

    ok, reason = verify_sender(
        msg, expected_sender=settings.ASTM_ALERT_SENDER, require_auth=settings.ASTM_ALERT_REQUIRE_AUTH
    )
    if not ok:
        db.add(ProcessedEmail(message_id=message_id, status="rejected", detail=reason))
        await db.commit()
        log.warning("astm_alert_rejected", reason=reason)
        return {"status": "rejected", "reason": reason, "notify": []}

    parsed = parse_alert_text(extract_body_text(msg))
    if not parsed.entries and not parsed.work_items:
        detail = f"no entries parsed; unsupported sections: {parsed.unsupported_sections}"
        db.add(ProcessedEmail(message_id=message_id, status="unparsed", detail=detail[:500]))
        await db.commit()
        log.error("astm_alert_unparsed", unsupported=parsed.unsupported_sections)
        return {"status": "unparsed", "notify": []}

    created = updated = 0
    notify: list[tuple[str, str]] = []
    held = await _load_held(db)
    for entry in parsed.entries:
        try:
            async with db.begin_nested():
                outcome, std_id = await _apply_entry(db, entry, held)
        except Exception as exc:  # noqa: BLE001 - one bad entry must not drop the rest
            log.warning("astm_entry_failed", designation=entry.designation, error=str(exc))
            continue
        if outcome == "new":
            created += 1
        elif outcome == "updated":
            updated += 1
        if std_id:
            notify.append((outcome, str(std_id)))

    work_items = await _store_work_items(db, parsed.work_items, held)
    notes = []
    if parsed.unsupported_sections:
        notes.append(f"unsupported sections: {parsed.unsupported_sections}")
    if parsed.work_items:
        notes.append(f"work items: {len(parsed.work_items)} seen, {work_items} stored")
    db.add(
        ProcessedEmail(
            message_id=message_id,
            status="ok",
            detail="; ".join(notes)[:500] or None,
            entries_found=len(parsed.entries),
            created_count=created,
            updated_count=updated,
        )
    )
    await db.commit()
    log.info(
        "astm_alert_ingested",
        entries=len(parsed.entries), created=created, updated=updated,
        work_items_seen=len(parsed.work_items), work_items_stored=work_items,
    )
    return {
        "status": "ok",
        "entries": len(parsed.entries),
        "created": created,
        "updated": updated,
        "work_items": work_items,
        "notify": notify,
    }
