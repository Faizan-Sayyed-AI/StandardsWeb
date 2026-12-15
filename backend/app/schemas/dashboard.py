"""
Pydantic schema for the dashboard stats endpoint (M3).

GET /dashboard/stats → DashboardStats
"""

import uuid
from datetime import datetime

from pydantic import BaseModel


class DashboardStats(BaseModel):
    # total_standards / active_standards count the library as the Standards page
    # shows it: one row per version group, keeping parents that carry an edition
    # or are purchased.
    total_standards: int
    active_standards: int
    # Every purchased row, including superseded editions and standards with no
    # edition — this is "what we have bought", not "what is current".
    purchased_standards: int
    # The purchased subset of total_standards above — same population, so this
    # is the only purchase count that can be shown as a percentage of it.
    purchased_current_standards: int
    total_feeds: int
    enabled_feeds: int
    events_last_7_days: int
    open_alerts: int
    critical_open_alerts: int


class RecentEvent(BaseModel):
    """One change event in the last N days, with its standard's identity."""

    id: uuid.UUID
    standard_id: uuid.UUID
    iso_reference: str
    title: str
    event_type: str
    created_at: datetime


class RecentEventsResponse(BaseModel):
    items: list[RecentEvent]
    total: int
