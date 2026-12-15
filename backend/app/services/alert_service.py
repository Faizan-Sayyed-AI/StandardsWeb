"""
Alert service.

An alert is raised when something happens to a standard the organisation has
purchased: withdrawn, replaced, revised, amended, or a stage/status change. Alerts
are stored in the `notifications` table (one row per active user) and surfaced on the
Alerts page; ordinary events on standards we do not hold raise no in-app alert.

A standard is "held" when it, or another edition in its version group, its parent
(for an amendment) or one of its amendments has been purchased — so a new edition of
a standard we bought still alerts even though the new row itself is not purchased.
"""

import uuid
from typing import Literal

import structlog
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError, NotFoundError
from app.models.notification import Notification, NotificationSeverity
from app.models.standard import Standard

log = structlog.get_logger(__name__)

# Events that raise an alert, and how serious each is.
CRITICAL_EVENTS = ("withdrawn", "replaced")
IMPORTANT_EVENTS = ("updated", "amended", "status_change")
ALERT_EVENTS = CRITICAL_EVENTS + IMPORTANT_EVENTS

AlertState = Literal["open", "acknowledged", "all"]


def severity_for(event_type: str) -> NotificationSeverity:
    return NotificationSeverity.critical if event_type in CRITICAL_EVENTS else NotificationSeverity.warning


_DETAIL_FIELDS = (
    ("title", "Title"),
    ("status", "Status"),
    ("edition", "Edition"),
    ("tc_committee", "Committee"),
    ("published_date", "Stage date"),
)


def _clip(value, limit: int = 60) -> str:
    text = "—" if value in (None, "") else str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def classify_change(event_type: str, old: dict | None, new: dict | None) -> dict | None:
    """
    Work out what an "updated" history entry really means, or None if it is not
    worth an alert. Other event types pass straight through.

    * first time ISO fills in a record's empty stage -> not a change, no alert
    * stage moved (and the standard is now withdrawn) -> a withdrawal
    * stage moved                                      -> a stage change
    * a title/edition/committee/date changed           -> a details change
    * an ASTM edition replaced by a newer one          -> a revision
    """
    if event_type != "updated":
        return {"event_type": event_type}
    old, new = old or {}, new or {}

    if "previous_edition" in old:
        return {"event_type": "updated", "kind": "revised"}

    old_stage, new_stage = old.get("stage"), new.get("stage")
    if "stage" in old and not old_stage and new_stage:
        return None

    if old_stage and new_stage and old_stage != new_stage:
        if new.get("status") == "withdrawn" and old.get("status") != "withdrawn":
            return {"event_type": "withdrawn"}
        return {
            "event_type": "status_change",
            "old_stage": old_stage,
            "new_stage": new_stage,
            "stage_name": new.get("stage_name"),
        }

    for key, label in _DETAIL_FIELDS:
        if old.get(key) != new.get(key) and (old.get(key) or new.get(key)):
            return {
                "event_type": "updated",
                "kind": "details",
                "field": label,
                "old": old.get(key),
                "new": new.get(key),
            }
    return None


def alert_label(title: str) -> str:
    """Short name of the alert kind, taken from its title ("Stage changed: ISO 1" -> "Stage changed")."""
    return title.split(":", 1)[0].strip()


def alert_content(
    event_type: str, standard: Standard, held_reference: str | None, change: dict | None = None
) -> tuple[str, str]:
    """Title and body for an alert, written for someone who owns the standard."""
    ref = standard.iso_reference
    change = change or {}
    status = getattr(standard.status, "value", standard.status)
    held = ""
    if held_reference and held_reference != ref:
        held = f" You hold {held_reference}."

    if event_type == "updated" and change.get("kind") == "details":
        updated = (
            f"Details changed: {ref}",
            f"{change['field']} changed on {ref}: {_clip(change.get('old'))} → {_clip(change.get('new'))}. "
            f"Check whether it affects you.{held}",
        )
    elif event_type == "status_change" and change.get("new_stage"):
        name = f" ({change['stage_name']})" if change.get("stage_name") else ""
        updated = (
            f"Stage changed: {ref}",
            f"{ref} moved from stage {change['old_stage']} to {change['new_stage']}{name} — {standard.title}.{held}",
        )
    else:
        updated = (f"Revised: {ref}", f"{ref} has a new revision — {standard.title}. Check what changed.{held}")

    titles = {
        "withdrawn": (f"Withdrawn: {ref}", f"{ref} has been withdrawn — {standard.title}. Action needed: you hold this standard.{held}"),
        "replaced": (f"Replaced: {ref}", f"{ref} has been replaced by a newer edition — {standard.title}. Review the replacement.{held}"),
        "updated": updated,
        "amended": (f"Amended: {ref}", f"An amendment was published for {ref} — {standard.title}.{held}"),
        "status_change": (
            f"Status changed: {ref}",
            f"{ref} changed status — now {standard.stage_name or status} — {standard.title}.{held}",
        ),
    }
    if event_type == "status_change" and change.get("new_stage"):
        return updated
    return titles[event_type]


async def held_reference(db: AsyncSession, standard: Standard) -> str | None:
    """Reference of the purchased standard that makes `standard` 'held', or None if we hold none."""
    if standard.is_purchased:
        return standard.iso_reference

    family = [Standard.id == standard.id]
    if standard.base_reference:
        family.append(Standard.base_reference == standard.base_reference)
    if standard.parent_standard_id:
        family.append(Standard.id == standard.parent_standard_id)
        family.append(Standard.parent_standard_id == standard.parent_standard_id)
    family.append(Standard.parent_standard_id == standard.id)

    row = await db.execute(
        select(Standard.iso_reference)
        .where(Standard.is_purchased.is_(True), or_(*family))
        .order_by(Standard.iso_reference)
        .limit(1)
    )
    return row.scalar_one_or_none()


def _state_filter(state: AlertState) -> list:
    if state == "open":
        return [Notification.is_read.is_(False)]
    if state == "acknowledged":
        return [Notification.is_read.is_(True)]
    return []


async def list_alerts(
    user_id: uuid.UUID,
    db: AsyncSession,
    *,
    state: AlertState = "open",
    severity: NotificationSeverity | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[tuple[Notification, Standard | None]], int]:
    """The user's alerts, critical first and newest first, with the standard each is about."""
    conditions = [Notification.user_id == user_id, *_state_filter(state)]
    if severity is not None:
        conditions.append(Notification.severity == severity)

    total = (await db.execute(select(func.count(Notification.id)).where(*conditions))).scalar_one()

    critical_first = (Notification.severity == NotificationSeverity.critical).desc()
    rows = await db.execute(
        select(Notification, Standard)
        .outerjoin(Standard, Standard.id == Notification.related_standard_id)
        .where(*conditions)
        .order_by(critical_first, Notification.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return [(n, s) for n, s in rows.all()], total


async def alert_summary(user_id: uuid.UUID, db: AsyncSession) -> dict[str, int]:
    """Counts for the bell, the sidebar and the dashboard banner."""
    row = await db.execute(
        select(
            func.count(Notification.id).filter(Notification.is_read.is_(False)),
            func.count(Notification.id).filter(
                Notification.is_read.is_(False), Notification.severity == NotificationSeverity.critical
            ),
            func.count(Notification.id).filter(Notification.is_read.is_(True)),
        ).where(Notification.user_id == user_id)
    )
    open_total, critical_open, acknowledged = row.one()
    return {
        "open": open_total,
        "critical_open": critical_open,
        "important_open": open_total - critical_open,
        "acknowledged": acknowledged,
    }


async def acknowledge_alert(alert_id: uuid.UUID, user_id: uuid.UUID, db: AsyncSession) -> Notification:
    alert = await db.get(Notification, alert_id)
    if alert is None:
        raise NotFoundError("Alert")
    if alert.user_id != user_id:
        raise ForbiddenError("This alert belongs to another user")
    alert.is_read = True
    await db.flush()
    return alert


async def acknowledge_all(user_id: uuid.UUID, db: AsyncSession) -> int:
    result = await db.execute(
        update(Notification)
        .where(Notification.user_id == user_id, Notification.is_read.is_(False))
        .values(is_read=True)
        .returning(Notification.id)
    )
    count = len(result.all())
    log.info("alerts_acknowledged_all", user_id=str(user_id), count=count)
    return count
