"""
Alerts router — /api/v1/alerts/*

An alert means something happened to a standard we have purchased (withdrawn, replaced,
revised, amended, status change).

Endpoints:
  GET  /alerts                   — The current user's alerts, critical first (viewer+)
  GET  /alerts/summary           — Open / critical / acknowledged counts (bell polling)
  POST /alerts/{id}/acknowledge  — Acknowledge one alert
  POST /alerts/acknowledge-all   — Acknowledge every open alert
"""

import uuid

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DBSession
from app.models.notification import Notification, NotificationSeverity
from app.models.standard import Standard
from app.schemas.alert import AlertResponse, AlertSummary
from app.schemas.pagination import Page
from app.services import alert_service

router = APIRouter(prefix="/alerts", tags=["Alerts"])


def _to_response(alert: Notification, standard: Standard | None) -> AlertResponse:
    status = None
    if standard is not None:
        status = standard.status.value if hasattr(standard.status, "value") else str(standard.status)
    return AlertResponse(
        id=alert.id,
        event_type=alert.event_type,
        severity=alert.severity,
        title=alert.title,
        label=alert_service.alert_label(alert.title),
        body=alert.body,
        is_acknowledged=alert.is_read,
        created_at=alert.created_at,
        standard_id=alert.related_standard_id,
        standard_reference=standard.iso_reference if standard else None,
        standard_title=standard.title if standard else None,
        standard_status=status,
    )


@router.get("/summary", response_model=AlertSummary, summary="Alert counts for the current user (viewer+)")
async def alert_summary(db: DBSession, current_user: CurrentUser) -> AlertSummary:
    return AlertSummary(**await alert_service.alert_summary(current_user.id, db))


@router.get("", response_model=Page[AlertResponse], summary="List alerts for the current user (viewer+)")
async def list_alerts(
    db: DBSession,
    current_user: CurrentUser,
    state: alert_service.AlertState = Query(default="open", description="open, acknowledged or all"),
    severity: NotificationSeverity | None = Query(default=None, description="critical or warning"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[AlertResponse]:
    rows, total = await alert_service.list_alerts(
        current_user.id, db, state=state, severity=severity, page=page, page_size=page_size
    )
    return Page[AlertResponse](
        items=[_to_response(a, s) for a, s in rows], total=total, page=page, page_size=page_size
    )


@router.post("/acknowledge-all", summary="Acknowledge all open alerts (viewer+)")
async def acknowledge_all(db: DBSession, current_user: CurrentUser) -> dict:
    return {"acknowledged": await alert_service.acknowledge_all(current_user.id, db)}


@router.post("/{alert_id}/acknowledge", response_model=AlertResponse, summary="Acknowledge one alert (viewer+)")
async def acknowledge(alert_id: uuid.UUID, db: DBSession, current_user: CurrentUser) -> AlertResponse:
    alert = await alert_service.acknowledge_alert(alert_id, current_user.id, db)
    standard = await db.get(Standard, alert.related_standard_id) if alert.related_standard_id else None
    return _to_response(alert, standard)
