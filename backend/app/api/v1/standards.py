"""
Standards router — /api/v1/standards/*

Read-only endpoints for M3 UI. Write operations (purchase, status update)
are added in M4/M6.

Endpoints:
  GET /standards           — Filtered/sorted/paginated list (viewer+)
  GET /standards/{id}      — Standard detail (viewer+)
  GET /standards/{id}/history — Change history timeline (viewer+)
"""

import uuid
from typing import Literal

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DBSession, ManagerOrAdminUser
from app.models.standard import StandardStatus
from app.schemas.pagination import Page
from app.schemas.standard import (
    StandardCreate,
    StandardDetail,
    StandardDetailWithAmendments,
    StandardGrouped,
    StandardHistoryItem,
    StandardListItem,
    RevisionSummaryOut,
)
from app.services import standard_service

router = APIRouter(prefix="/standards", tags=["Standards"])


@router.get(
    "",
    response_model=Page[StandardListItem] | Page[StandardGrouped],
    summary="List standards — filterable, sortable, paginated (viewer+), grouped by base reference by default",
)
async def list_standards(
    db: DBSession,
    _: CurrentUser,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    search: str | None = Query(default=None, description="Search iso_reference, title, committee"),
    status: StandardStatus | None = Query(default=None),
    tc_committee: str | None = Query(default=None),
    standards_body: str | None = Query(default=None),
    stage: str | None = Query(
        default=None,
        description="Exact stage_code (e.g. '60.60') or a phase prefix like '20.x'",
    ),
    is_purchased: bool | None = Query(default=None),
    sort_by: Literal[
        "iso_reference", "title", "updated_at", "status", "created_at", "published_date", "relevance"
    ] = Query(
        default="updated_at",
        description="'relevance' is accepted for older clients and sorts like updated_at.",
    ),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    require_edition: bool = Query(
        default=False,
        description="Hide standards with no edition. A standard that heads a "
        "version hierarchy is kept even without one, so its editions stay "
        "reachable. Defaults to false, i.e. return everything.",
    ),
    grouped: bool = Query(
        default=True,
        description="Group pre-publication draft/stage variants by base reference. "
        "Set false for the flat, ungrouped list (existing behaviour).",
    ),
) -> Page[StandardListItem] | Page[StandardGrouped]:
    if grouped:
        groups, total = await standard_service.get_grouped_standards(
            db,
            page=page,
            page_size=page_size,
            search=search,
            status=status,
            tc_committee=tc_committee,
            standards_body=standards_body,
            stage=stage,
            is_purchased=is_purchased,
            require_edition=require_edition,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        return Page[StandardGrouped](
            items=groups,
            total=total,
            page=page,
            page_size=page_size,
        )

    standards, total = await standard_service.list_standards(
        db,
        page=page,
        page_size=page_size,
        search=search,
        status=status,
        tc_committee=tc_committee,
        standards_body=standards_body,
        stage=stage,
        is_purchased=is_purchased,
        require_edition=require_edition,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return Page[StandardListItem](
        items=[StandardListItem.model_validate(s) for s in standards],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=StandardDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Manually add a standard (manager+)",
)
async def create_standard(
    payload: StandardCreate,
    db: DBSession,
    current_user: ManagerOrAdminUser,
) -> StandardDetail:
    """
    Add a standard by hand — for standards bodies (ASTM, etc.) with no RSS feed.
    Returns 409 if a standard with this reference already exists.
    """
    standard = await standard_service.create_standard_manually(payload, current_user.id, db)
    await db.commit()

    from app.tasks.notifications import send_bulk_notification
    send_bulk_notification.delay({
        "event_type": "new",
        "standard_id": str(standard.id),
        "triggered_by_id": str(current_user.id),
    })

    flags = await standard_service.get_purchasability(standard, db)
    return StandardDetail(
        **StandardDetail.model_validate(standard).model_dump(exclude=set(flags)),
        **flags,
    )


@router.get(
    "/committees",
    response_model=list[str],
    summary="List distinct TC committees across all standards, for filter dropdowns (viewer+)",
)
async def list_committees(
    db: DBSession,
    _: CurrentUser,
) -> list[str]:
    return await standard_service.list_committees(db)


@router.get(
    "/standards-bodies",
    response_model=list[str],
    summary="List distinct standards bodies across all standards, for filter dropdowns (viewer+)",
)
async def list_standards_bodies(
    db: DBSession,
    _: CurrentUser,
) -> list[str]:
    return await standard_service.list_standards_bodies(db)


@router.get(
    "/{standard_id}",
    response_model=StandardDetailWithAmendments,
    summary="Standard detail (viewer+)",
)
async def get_standard(
    standard_id: uuid.UUID,
    db: DBSession,
    _: CurrentUser,
) -> StandardDetailWithAmendments:
    """Fetch a single standard's full detail including linked amendments. Returns 404 if not found."""
    standard = await standard_service.get_standard(standard_id, db)
    amendments = await standard_service.get_amendments(standard_id, db)
    flags = await standard_service.get_purchasability(standard, db)
    return StandardDetailWithAmendments(
        **StandardDetail.model_validate(standard).model_dump(exclude=set(flags)),
        **flags,
        amendments=[StandardListItem.model_validate(a) for a in amendments],
    )


@router.get(
    "/{standard_id}/revision-summary",
    response_model=RevisionSummaryOut | None,
    summary="What this revision changed (viewer+); null when there is nothing to show",
)
async def get_revision_summary(
    standard_id: uuid.UUID,
    db: DBSession,
    _: CurrentUser,
) -> RevisionSummaryOut | None:
    from app.services import revision_service

    row = await revision_service.get_ready_summary(db, standard_id)
    if row is None or not row.summary:
        return None
    return RevisionSummaryOut(
        kind=row.kind,
        compared_to_reference=row.compared_to_reference,
        summary=row.summary,
        changes=row.changes or [],
    )


@router.post(
    "/{standard_id}/revision-summary/refresh",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Rebuild the revision summary in the background (manager+)",
)
async def refresh_revision_summary(
    standard_id: uuid.UUID,
    db: DBSession,
    _: ManagerOrAdminUser,
) -> dict:
    from app.tasks.revisions import generate_revision_summary

    await standard_service.get_standard(standard_id, db)  # 404 if it does not exist
    generate_revision_summary.delay(str(standard_id), True)
    return {"queued": True}


@router.get(
    "/{standard_id}/history",
    response_model=Page[StandardHistoryItem],
    summary="Standard change history (viewer+)",
)
async def get_standard_history(
    standard_id: uuid.UUID,
    db: DBSession,
    _: CurrentUser,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> Page[StandardHistoryItem]:
    """
    Return the paginated change history timeline for a standard (newest first).
    Returns 404 if the standard doesn't exist.
    """
    history, total = await standard_service.get_standard_history(
        standard_id, db, page=page, page_size=page_size
    )
    return Page[StandardHistoryItem](
        items=[StandardHistoryItem.model_validate(h) for h in history],
        total=total,
        page=page,
        page_size=page_size,
    )


from pydantic import BaseModel

class StandardPurchaseRequest(BaseModel):
    purchase_notes: str | None = None


@router.post(
    "/{standard_id}/purchase",
    response_model=StandardDetail,
    summary="Mark standard as purchased (manager+)",
)
async def purchase_standard(
    standard_id: uuid.UUID,
    payload: StandardPurchaseRequest,
    db: DBSession,
    current_user: ManagerOrAdminUser,
) -> StandardDetail:
    """Mark standard as purchased. Triggers notifications and logs audit. Idempotent — repeat calls are a no-op."""
    standard, newly_purchased = await standard_service.purchase_standard(
        standard_id=standard_id,
        actor_id=current_user.id,
        purchase_notes=payload.purchase_notes,
        db=db,
    )

    await db.commit()

    if newly_purchased:
        # Trigger bulk notifications (in-app notifications for all users + email mapped lists)
        from app.tasks.notifications import send_bulk_notification
        send_bulk_notification.delay({
            "event_type": "purchased",
            "standard_id": str(standard.id),
            "triggered_by_id": str(current_user.id),
        })

    flags = await standard_service.get_purchasability(standard, db)
    return StandardDetail(
        **StandardDetail.model_validate(standard).model_dump(exclude=set(flags)),
        **flags,
    )

