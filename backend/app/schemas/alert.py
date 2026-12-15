"""
Pydantic schemas for the alerts API.

GET  /alerts                      -> Page[AlertResponse]
GET  /alerts/summary              -> AlertSummary
POST /alerts/{id}/acknowledge     -> AlertResponse
POST /alerts/acknowledge-all      -> {"acknowledged": N}
"""

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models.notification import NotificationSeverity


class AlertResponse(BaseModel):
    id: uuid.UUID
    event_type: str
    severity: NotificationSeverity
    title: str
    label: str
    body: str
    is_acknowledged: bool
    created_at: datetime
    standard_id: uuid.UUID | None
    standard_reference: str | None
    standard_title: str | None
    standard_status: str | None


class AlertSummary(BaseModel):
    open: int
    critical_open: int
    important_open: int
    acknowledged: int
