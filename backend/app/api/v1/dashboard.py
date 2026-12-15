"""
Dashboard router — /api/v1/dashboard/*

Endpoints:
  GET /dashboard/stats  — Aggregate counts for the dashboard summary cards (viewer+)
  GET /dashboard/events — Recent change events behind the "Events (7 days)" card (viewer+)
"""

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DBSession
from app.schemas.dashboard import DashboardStats, RecentEventsResponse
from app.services import dashboard_service

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get(
    "/stats",
    response_model=DashboardStats,
    summary="Dashboard summary statistics (viewer+)",
)
async def get_stats(db: DBSession, current_user: CurrentUser) -> DashboardStats:
    """
    Return aggregate counts for the dashboard:
    total/active/purchased standards, total/enabled feeds,
    events in last 7 days, unread notifications for the current user.
    """
    return await dashboard_service.get_dashboard_stats(current_user.id, db)


@router.get(
    "/events",
    response_model=RecentEventsResponse,
    summary="Recent change events (viewer+)",
)
async def get_events(
    db: DBSession,
    current_user: CurrentUser,
    days: int = Query(default=7, ge=1, le=90),
    limit: int = Query(default=50, ge=1, le=200),
) -> RecentEventsResponse:
    items, total = await dashboard_service.get_recent_events(db, days=days, limit=limit)
    return RecentEventsResponse(items=items, total=total)
