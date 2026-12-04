"""
Celery task: read ASTM Standards Tracker alerts from the dedicated mailbox.

Every ASTM_ALERT poll: connect over IMAP/SSL, fetch recent mail from the ASTM
sender (BODY.PEEK, so nothing is marked read), hand each message to
astm_alert_service. Message-ID dedupe makes repeated polling harmless.
"""

import asyncio
import imaplib
from datetime import datetime, timedelta, timezone

import structlog

from app.celery_app import celery
from app.config import settings

log = structlog.get_logger(__name__)


def fetch_alert_messages() -> list[bytes]:
    since = (datetime.now(timezone.utc) - timedelta(days=settings.ASTM_ALERT_LOOKBACK_DAYS)).strftime("%d-%b-%Y")
    imap = imaplib.IMAP4_SSL(settings.ASTM_IMAP_HOST, settings.ASTM_IMAP_PORT, timeout=60)
    try:
        imap.login(settings.ASTM_IMAP_USER, settings.ASTM_IMAP_PASSWORD)
        imap.select(settings.ASTM_IMAP_FOLDER, readonly=True)
        typ, data = imap.search(None, "FROM", f'"{settings.ASTM_ALERT_SENDER}"', "SINCE", since)
        if typ != "OK":
            return []
        messages: list[bytes] = []
        for num in data[0].split():
            typ, parts = imap.fetch(num, "(BODY.PEEK[])")
            if typ == "OK" and parts and isinstance(parts[0], tuple):
                messages.append(parts[0][1])
        return messages
    finally:
        try:
            imap.logout()
        except Exception:  # noqa: BLE001
            pass


async def _ingest_all(messages: list[bytes]) -> dict:
    from app.database import async_session_factory
    from app.services.astm_alert_service import ingest_alert_email
    from app.tasks.notifications import send_bulk_notification

    totals = {
        "messages": len(messages), "processed": 0, "created": 0, "updated": 0,
        "work_items": 0, "notify_failed": 0,
    }
    for raw in messages:
        async with async_session_factory() as db:
            result = await ingest_alert_email(db, raw)
        if result["status"] == "ok":
            totals["processed"] += 1
            totals["created"] += result["created"]
            totals["updated"] += result["updated"]
            totals["work_items"] += result["work_items"]
        # Committed before notifying, so workers always find the standard. Each
        # notification is independent: a broker error must not drop the others.
        for event_type, std_id in result["notify"]:
            try:
                send_bulk_notification.delay({"event_type": event_type, "standard_id": std_id})
            except Exception as exc:  # noqa: BLE001
                totals["notify_failed"] += 1
                log.error("astm_notify_failed", standard_id=std_id, event_type=event_type, error=str(exc))
    return totals


@celery.task(name="app.tasks.astm_alerts.poll_astm_alerts", queue="maintenance", bind=True, max_retries=0)
def poll_astm_alerts(self) -> dict:  # type: ignore[no-untyped-def]
    if not settings.ASTM_ALERTS_ENABLED:
        return {"status": "skipped", "reason": "astm_alerts_disabled"}
    if not (settings.ASTM_IMAP_USER and settings.ASTM_IMAP_PASSWORD):
        log.error("astm_alerts_missing_credentials")
        return {"status": "error", "reason": "ASTM_IMAP_USER/ASTM_IMAP_PASSWORD not set"}
    try:
        messages = fetch_alert_messages()
        return {"status": "ok", **asyncio.run(_ingest_all(messages))}
    except Exception as exc:  # noqa: BLE001
        log.error("poll_astm_alerts_failed", error=str(exc))
        return {"status": "error", "reason": str(exc)}
