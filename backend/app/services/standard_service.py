"""
Standards read service (M3).

All endpoints are read-only in M3. Write operations (purchase, status change)
are added in M4/M6. Supports filtered, sorted, paginated list queries.
"""

import uuid
from typing import Literal

import structlog
from sqlalchemy import Integer, String, any_, case, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import ARRAY, UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.exceptions import AppValidationError, ConflictError, NotFoundError
from app.core.iso_stages import is_draft_stage
from app.models.document import Document
from app.models.document_tag import DocumentTag, DocumentTagStatus
from app.models.standard import Standard, StandardStatus
from app.models.standard_history import StandardHistory
from app.schemas.standard import StandardCreate, StandardGrouped, StandardListItem, StandardVersion
from app.services import search_index

log = structlog.get_logger(__name__)


def _edition_year_sql(entity=Standard):
    """
    The edition's year, used to order the versions of one standard.

    `published_date` cannot do this job: it holds the date of the last stage
    change the feed reported, not the date the edition was published. So a
    withdrawn 2018 edition and the live 2025 edition that replaced it both carry
    the withdrawal date and tie — after which ordering fell to the random UUID
    tie-break, which is why the current edition was often not the row shown
    first. 2,497 rows in production disagree with their own edition year.

    The edition is carried by `edition` ("2025") or by the year in the reference
    ("ISO 10993-1:2025"). For an amendment such as "ISO 9001:2015/AMD 1:2024" the
    first year is the base edition's, which is what groups it with 2015.
    """
    return func.coalesce(
        cast(
            func.nullif(
                func.substring(func.coalesce(entity.edition, ""), r"(\d{4})"), ""
            ),
            Integer,
        ),
        cast(
            func.nullif(func.substring(entity.iso_reference, r":(\d{4})"), ""), Integer
        ),
    )


def _is_amendment_sql(entity=Standard):
    """
    1 for amendment/corrigendum rows, so a base edition sorts above its own
    amendments instead of being pushed below them.

    Anchored on ":<year>/" because AMD/COR only ever appear as a suffix
    ("ISO 4287:1997/AMD 1:2009"), while a bare "/" also introduces designation
    prefixes that are not amendments at all ("ISO/TS 6892-5", "ISO/CD 12111").
    """
    return case(
        (entity.iso_reference.op("~")(r":\d{4}/(AMD|COR|DAMD)"), 1),
        else_=0,
    )


def _version_order_sql(entity=Standard):
    """
    Newest edition first, then back through the previous editions.

    Ordering key, in priority order:
      1. edition year, descending (rows with no year sort last)
      2. base edition before its own amendments/corrigenda
      3. last stage change, descending — separates two rows of the same edition
      4. id — a stable tie-break so pagination does not shuffle between requests
    """
    return (
        _edition_year_sql(entity).desc().nulls_last(),
        _is_amendment_sql(entity).asc(),
        entity.published_date.desc().nulls_last(),
        entity.id,
    )


def _has_edition_sql(entity=Standard):
    """
    True when the row carries an edition — i.e. the list's Edition column would
    show a value rather than "—".

    Treats NULL, "" and whitespace alike so a blank imported edition counts as
    missing, not as present.

    The trim set is spelled out because Postgres' one-argument btrim() strips
    spaces only — a tab- or newline-only edition survived it and counted as a
    present edition (tests/test_edition_ordering.py::test_has_edition).
    """
    return func.nullif(
        func.btrim(func.coalesce(entity.edition, ""), " \t\r\n"), ""
    ).isnot(None)


def _group_key_sql():
    """
    The value that identifies one version group.

    Rows with no base_reference are each their own singleton group keyed by id.
    nullif(base_reference, '') folds an empty string into the NULL case, so a
    blank base_reference (e.g. from a backfill/import) yields a singleton group
    instead of collapsing every such row into one shared '' group.
    """
    return func.coalesce(
        func.nullif(Standard.base_reference, ""), cast(Standard.id, String)
    )


def _group_primaries_subquery():
    """
    One row per version group — the group's newest edition.

    DISTINCT ON keeps the first row per group under this ORDER BY, so the
    version ordering is what decides which edition represents the group.
    Shared by the library list and the dashboard KPIs so the two never drift
    apart on what counts as a standard.
    """
    group_key = _group_key_sql()
    return (
        select(Standard)
        .where(Standard.parent_standard_id.is_(None))
        .distinct(group_key)
        .order_by(group_key, *_version_order_sql(Standard))
        .subquery("group_primaries")
    )


def _in_default_library_sql(entity):
    """
    Whether a group's parent belongs in the default library view.

    A parent qualifies by carrying an edition, or by having been purchased —
    a standard the organisation owns is never hidden for want of an edition.
    Many ASTM/IEC/ANSI designations carry no year at all, so the edition rule
    alone hid 27 purchased standards.
    """
    return or_(_has_edition_sql(entity), entity.is_purchased.is_(True))


def library_parents_subquery(*, require_edition: bool = True):
    """
    The standards the library list shows by default: one row per version group,
    keeping groups whose parent has an edition or is purchased.

    Exposed so the dashboard KPIs count the same population the Standards page
    displays — a flat COUNT(*) over `standards` counts every historical edition
    and every amendment row, which is why the KPI used to read far higher than
    the list.
    """
    primary = aliased(Standard, _group_primaries_subquery())
    query = select(primary)
    if require_edition:
        query = query.where(_in_default_library_sql(primary))
    return query.subquery("library_parents")


def _stage_matches_sql(stage_filter: str, entity=Standard):
    """
    Build the SQLAlchemy condition for a stage filter.

    A filter ending in ".x" (e.g. "20.x") means "any stage in this phase" —
    matched as a prefix. Anything else is an exact stage_code match. Mirrors
    the frontend's matchesStageFilter() semantics in StandardsPage.tsx.

    `entity` allows applying the filter to an aliased Standard (grouped path).
    """
    if stage_filter.endswith(".x"):
        prefix = stage_filter[:-1]  # "20.x" -> "20."
        return entity.stage_code.like(f"{prefix}%")
    return entity.stage_code == stage_filter


def _id_array(ids: list[uuid.UUID]):
    """One bound uuid[] parameter, so a large result set never hits the bind-parameter limit."""
    return literal(ids, ARRAY(PG_UUID(as_uuid=True)))


async def list_standards(
    db: AsyncSession,
    *,
    page: int = 1,
    page_size: int = 20,
    search: str | None = None,
    status: StandardStatus | None = None,
    tc_committee: str | None = None,
    standards_body: str | None = None,
    stage: str | None = None,
    is_purchased: bool | None = None,
    require_edition: bool = False,
    sort_by: str = "updated_at",
    sort_order: Literal["asc", "desc"] = "desc",
) -> tuple[list[Standard], int]:
    """
    Return a filtered, sorted, paginated list of standards.

    Args:
        search:       Free-text search across iso_reference and title.
        status:       Filter by StandardStatus enum value.
        tc_committee: Exact match on tc_committee field.
        standards_body: Exact match on standards_body field.
        stage:        Exact stage_code match, or a ".x" phase prefix (e.g. "20.x").
        is_purchased: Filter by purchase flag.
        require_edition: Drop rows whose edition is blank.
        sort_by:      Column name — one of: iso_reference, title, updated_at, status.
        sort_order:   'asc' or 'desc'.

    Returns:
        (standards, total_matching_count)
    """
    # Build base query
    query = select(Standard)

    # Apply filters
    conditions = []
    ranked_ids: list[uuid.UUID] | None = None
    if search and search.strip():
        # BM25 over reference, title, committee and document tags (see search_index).
        ranked_ids = await search_index.ranked_standard_ids(db, search)
        conditions.append(Standard.id == any_(_id_array(ranked_ids)))
    if status is not None:
        conditions.append(Standard.status == status)
    if tc_committee is not None:
        conditions.append(Standard.tc_committee == tc_committee)
    if standards_body is not None:
        conditions.append(Standard.standards_body == standards_body)
    if stage:
        conditions.append(_stage_matches_sql(stage))
    if is_purchased is not None:
        conditions.append(Standard.is_purchased == is_purchased)
    if require_edition:
        # The flat list has no grouping, so there is no hierarchy to spare.
        conditions.append(_in_default_library_sql(Standard))

    if conditions:
        from sqlalchemy import and_
        query = query.where(and_(*conditions))

    # Count total matching rows
    count_query = select(func.count()).select_from(query.subquery())
    total: int = (await db.execute(count_query)).scalar_one()

    # Apply sorting
    sort_column_map = {
        "iso_reference": Standard.iso_reference,
        "title": Standard.title,
        "updated_at": Standard.updated_at,
        "status": Standard.status,
        "created_at": Standard.created_at,
        "published_date": Standard.published_date,
    }
    sort_col = sort_column_map.get(sort_by, Standard.updated_at)
    # id tie-break keeps pagination stable when the sort column has ties (e.g.
    # bulk-imported rows sharing one updated_at) — same reason as the grouped
    # path. Without it, page membership shifts nondeterministically between
    # requests, so a row can appear on two pages or none.
    if sort_by == "relevance" and ranked_ids is not None:
        # Best BM25 match first; the position in the ranked array is the order.
        query = query.order_by(func.array_position(_id_array(ranked_ids), Standard.id))
    elif sort_order == "desc":
        query = query.order_by(sort_col.desc(), Standard.id)
    else:
        query = query.order_by(sort_col.asc(), Standard.id)

    # Apply pagination
    offset = (page - 1) * page_size
    query = query.offset(offset).limit(page_size)

    result = await db.execute(query)
    standards = list(result.scalars().all())
    return standards, total


async def get_grouped_standards(
    db: AsyncSession,
    *,
    page: int = 1,
    page_size: int = 20,
    search: str | None = None,
    status: StandardStatus | None = None,
    tc_committee: str | None = None,
    standards_body: str | None = None,
    stage: str | None = None,
    is_purchased: bool | None = None,
    require_edition: bool = False,
    sort_by: str = "updated_at",
    sort_order: Literal["asc", "desc"] = "desc",
) -> tuple[list[StandardGrouped], int]:
    """
    Return standards grouped by base_reference, with pre-publication draft/stage
    variants of the same number collapsed into one primary row plus a versions list.

    Amendment/corrigendum rows (parent_standard_id IS NOT NULL) never participate in
    grouping — they're excluded entirely, since they already have their own dedicated
    UI (the Amendments card on the parent standard's detail page).

    Filters apply only to whether a group's primary matches — a kept group's other
    versions ride along unfiltered.

    Everything happens in SQL: DISTINCT ON picks each group's primary (latest
    published_date, NULLs lowest, id as tie-break), filters/sort/pagination run
    over those primaries, and one second bounded query fetches the page's other
    versions. The table is never fully loaded into memory.
    """
    primary = aliased(Standard, _group_primaries_subquery())

    conditions = []
    ranked_ids: list[uuid.UUID] | None = None
    if search and search.strip():
        ranked_ids = await search_index.ranked_standard_ids(db, search)
        # A group matches when ANY of its editions matches, not only the one that
        # heads it: searching "ISO 10993-1:2018" must find the 2018 edition even
        # though the group is headed by 2025. The group's rank is its best member's.
        hit = aliased(Standard)
        search_rank = (
            select(func.min(func.array_position(_id_array(ranked_ids), hit.id)))
            .where(
                func.coalesce(func.nullif(hit.base_reference, ""), cast(hit.id, String))
                == func.coalesce(func.nullif(primary.base_reference, ""), cast(primary.id, String)),
                hit.parent_standard_id.is_(None),
            )
            .scalar_subquery()
        )
        conditions.append(search_rank.is_not(None))
    if status is not None:
        conditions.append(primary.status == status)
    if tc_committee is not None:
        conditions.append(primary.tc_committee == tc_committee)
    if standards_body is not None:
        conditions.append(primary.standards_body == standards_body)
    if stage:
        conditions.append(_stage_matches_sql(stage, primary))
    if is_purchased is not None:
        # Purchase is a property of one edition, not of the family, so this
        # filter asks whether ANY member of the group is purchased rather than
        # just its parent. Applied to the parent alone it hid every purchase
        # made against a superseded edition — 17 purchased standards were
        # unreachable through this filter.
        member = aliased(Standard)
        group_has_purchase = (
            select(1)
            .where(
                func.coalesce(
                    func.nullif(member.base_reference, ""), cast(member.id, String)
                )
                == func.coalesce(
                    func.nullif(primary.base_reference, ""), cast(primary.id, String)
                ),
                member.parent_standard_id.is_(None),
                member.is_purchased.is_(True),
            )
            .exists()
        )
        conditions.append(group_has_purchase if is_purchased else ~group_has_purchase)
    if require_edition:
        # The parent must carry an edition or be purchased, whether or not it
        # heads a version hierarchy.
        #
        # No editions become unreachable this way: _version_order_sql sorts rows
        # without a year last, so a parent lacks an edition only when no member
        # of its group has one, and no purchased row sits inside a group this
        # hides. Child rows are never filtered — the versions query below
        # deliberately rides along unfiltered, so an expanded hierarchy still
        # shows every edition it contains.
        conditions.append(_in_default_library_sql(primary))

    query = select(primary)
    if conditions:
        query = query.where(*conditions)

    total: int = (
        await db.execute(select(func.count()).select_from(query.subquery()))
    ).scalar_one()

    sort_column_map = {
        "iso_reference": primary.iso_reference,
        "title": primary.title,
        "updated_at": primary.updated_at,
        # Sorting by status orders by the Postgres native-enum declaration order
        # (not alphabetical). This is intentionally the same as the flat
        # list_standards path, so grouped and flat views stay consistent.
        "status": primary.status,
        "created_at": primary.created_at,
        "published_date": primary.published_date,
    }
    sort_col = sort_column_map.get(sort_by, primary.updated_at)
    # NULLs sort as the smallest value (the UI treats "no date" as oldest).
    # id tie-break keeps pagination stable: bulk-imported rows share one
    # updated_at, so without it page membership shifts between requests.
    if sort_by == "relevance" and ranked_ids is not None:
        query = query.order_by(search_rank, primary.id)
    elif sort_order == "desc":
        query = query.order_by(sort_col.desc().nulls_last(), primary.id)
    else:
        query = query.order_by(sort_col.asc().nulls_first(), primary.id)

    offset = (page - 1) * page_size
    query = query.offset(offset).limit(page_size)
    primaries = list((await db.execute(query)).scalars().all())

    # Second bounded query: every non-amendment member of the page's groups.
    versions_map: dict[str, list[Standard]] = {}
    group_refs = [p.base_reference for p in primaries if p.base_reference]
    if group_refs:
        members_result = await db.execute(
            select(Standard)
            .where(
                Standard.parent_standard_id.is_(None),
                Standard.base_reference.in_(group_refs),
            )
            .order_by(*_version_order_sql(Standard))
        )
        for member in members_result.scalars():
            versions_map.setdefault(member.base_reference, []).append(member)

    grouped: list[StandardGrouped] = []
    for p in primaries:
        members = versions_map.get(p.base_reference, []) if p.base_reference else []
        versions = [m for m in members if m.id != p.id]
        grouped.append(
            StandardGrouped(
                **StandardListItem.model_validate(p).model_dump(),
                base_reference=p.base_reference,
                versions=[StandardVersion.model_validate(v) for v in versions],
                versions_count=len(versions) + 1,
            )
        )

    return grouped, total


async def list_committees(db: AsyncSession) -> list[str]:
    """Return the distinct set of tc_committee values across all standards, for filter dropdowns."""
    result = await db.execute(
        select(Standard.tc_committee)
        .where(Standard.tc_committee.is_not(None))
        .distinct()
        .order_by(Standard.tc_committee.asc())
    )
    return [row[0] for row in result.all()]


async def list_standards_bodies(db: AsyncSession) -> list[str]:
    """Return the distinct set of standards_body values across all standards, for filter dropdowns."""
    result = await db.execute(
        select(Standard.standards_body)
        .where(Standard.standards_body.is_not(None))
        .distinct()
        .order_by(Standard.standards_body.asc())
    )
    return [row[0] for row in result.all()]


async def get_standard(standard_id: uuid.UUID, db: AsyncSession) -> Standard:
    """Fetch a single standard by UUID. Raises NotFoundError if missing."""
    standard = await db.get(Standard, standard_id)
    if standard is None:
        raise NotFoundError("Standard")
    return standard


DRAFT_BLOCKED_REASON = (
    "Not available — standard is still at draft stage ({stage}). "
    "Available once published."
)
NO_DOCUMENT_BLOCKED_REASON = (
    "Upload the standard document before marking it as purchased."
)


def _stage_label(standard: Standard) -> str:
    """Human-readable stage for a blocked-reason message."""
    return " ".join(
        p for p in (standard.stage_code, standard.stage_name) if p
    ) or "pre-publication"


def draft_blocked_reason(standard: Standard) -> str:
    """
    The user-facing reason a draft standard cannot be uploaded to or purchased.

    Shared by the purchase guard, the upload guard, and get_purchasability so
    the three can never disagree on the wording.
    """
    return DRAFT_BLOCKED_REASON.format(stage=_stage_label(standard))


async def get_purchasability(standard: Standard, db: AsyncSession) -> dict:
    """
    Derive upload/purchase availability for a standard.

    Async and session-taking on purpose: document_count needs a COUNT query.
    These values must never become lazy ORM properties on Standard — a lazy
    load triggered from synchronous code (e.g. building a response model)
    raises MissingGreenlet under async SQLAlchemy.
    """
    draft = is_draft_stage(standard.stage_code)

    count_result = await db.execute(
        select(func.count(Document.id)).where(
            Document.standard_id == standard.id,
            Document.is_current == True,  # noqa: E712
        )
    )
    document_count: int = count_result.scalar_one()

    can_upload = not draft
    can_purchase = not draft and document_count > 0 and not standard.is_purchased

    reason: str | None = None
    if draft:
        reason = draft_blocked_reason(standard)
    elif document_count == 0 and not standard.is_purchased:
        reason = NO_DOCUMENT_BLOCKED_REASON

    summary_result = await db.execute(
        select(DocumentTag.summary)
        .join(Document, Document.id == DocumentTag.document_id)
        .where(
            Document.standard_id == standard.id,
            Document.is_current == True,  # noqa: E712
            DocumentTag.status == DocumentTagStatus.ok,
            DocumentTag.summary.is_not(None),
            DocumentTag.summary != "",
        )
        .order_by(DocumentTag.completed_at.desc().nulls_last())
        .limit(1)
    )

    return {
        "description": summary_result.scalar_one_or_none(),
        "is_draft": draft,
        "document_count": document_count,
        "can_upload": can_upload,
        "can_purchase": can_purchase,
        "purchase_blocked_reason": reason,
    }


async def get_amendments(standard_id: uuid.UUID, db: AsyncSession) -> list[Standard]:
    """Return all child standards (amendments/corrigenda) linked to this parent."""
    result = await db.execute(
        select(Standard)
        .where(Standard.parent_standard_id == standard_id)
        .order_by(Standard.iso_reference.asc())
    )
    return list(result.scalars().all())


async def get_standard_history(
    standard_id: uuid.UUID,
    db: AsyncSession,
    *,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[StandardHistory], int]:
    """
    Return paginated change history for a standard (newest first).
    Raises NotFoundError if the standard doesn't exist.
    """
    # Verify standard exists
    standard = await db.get(Standard, standard_id)
    if standard is None:
        raise NotFoundError("Standard")

    count_result = await db.execute(
        select(func.count(StandardHistory.id)).where(
            StandardHistory.standard_id == standard_id
        )
    )
    total: int = count_result.scalar_one()

    offset = (page - 1) * page_size
    result = await db.execute(
        select(StandardHistory)
        .where(StandardHistory.standard_id == standard_id)
        .order_by(StandardHistory.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    history = list(result.scalars().all())
    return history, total


async def purchase_standard(
    standard_id: uuid.UUID,
    actor_id: uuid.UUID,
    purchase_notes: str | None,
    db: AsyncSession,
) -> tuple[Standard, bool]:
    """
    Mark standard as purchased, append standard history row, write audit log.

    Returns (standard, newly_purchased) — newly_purchased is False when the
    standard was already purchased, so callers (the API router) know not to
    re-dispatch a "purchased" notification broadcast on a no-op call.
    """
    import datetime
    from app.models.standard_history import EventSource, EventType, StandardHistory
    from app.services.audit_service import write_audit_log

    standard = await db.get(Standard, standard_id)
    if standard is None:
        raise NotFoundError("Standard")

    if standard.is_purchased:
        # Already purchased — a double-click or client retry shouldn't
        # re-append history or re-broadcast a "purchased" notification to
        # every active user.
        return standard, False

    # Order matters: the already-purchased no-op above stays first, so a
    # repeat call remains idempotent rather than turning into a 422.
    if is_draft_stage(standard.stage_code):
        raise AppValidationError(draft_blocked_reason(standard))

    doc_count = await db.execute(
        select(func.count(Document.id)).where(
            Document.standard_id == standard.id,
            Document.is_current == True,  # noqa: E712
        )
    )
    if doc_count.scalar_one() == 0:
        raise AppValidationError(NO_DOCUMENT_BLOCKED_REASON)

    old_snapshot = {
        "is_purchased": standard.is_purchased,
        "purchased_at": standard.purchased_at.isoformat() if standard.purchased_at else None,
        "purchased_by": str(standard.purchased_by) if standard.purchased_by else None,
        "purchase_notes": standard.purchase_notes,
    }

    standard.is_purchased = True
    standard.purchased_at = datetime.datetime.now(datetime.timezone.utc)
    standard.purchased_by = actor_id
    standard.purchase_notes = purchase_notes

    new_snapshot = {
        "is_purchased": True,
        "purchased_at": standard.purchased_at.isoformat(),
        "purchased_by": str(actor_id),
        "purchase_notes": purchase_notes,
    }

    history = StandardHistory(
        standard_id=standard.id,
        event_type=EventType.purchased,
        old_value=old_snapshot,
        new_value=new_snapshot,
        source=EventSource.manual,
        triggered_by=actor_id,
        notes="Standard purchased manually",
    )
    db.add(history)
    await db.flush()
    await db.refresh(standard)

    # Audit log
    await write_audit_log(
        db,
        action="standard.purchased",
        resource_type="standard",
        actor_id=actor_id,
        resource_id=standard.id,
        payload={
            "iso_reference": standard.iso_reference,
            "purchase_notes": purchase_notes,
        }
    )

    log.info("standard_purchased", standard_id=str(standard_id), actor_id=str(actor_id))
    return standard, True


async def create_standard_manually(
    payload: StandardCreate,
    actor_id: uuid.UUID,
    db: AsyncSession,
) -> Standard:
    """
    Create a standard by hand (admin/manager data entry), not via RSS discovery.

    Used for standards bodies (ASTM, etc.) that don't publish an RSS feed.
    Raises ConflictError if a standard with this iso_reference already exists.
    """
    # Local imports, matching purchase_standard()'s existing style in this same
    # file (avoids a module-level circular import between standard_service and
    # standard_history/audit_service/the feeds task module).
    from app.models.standard_history import EventSource, EventType, StandardHistory
    from app.services.audit_service import write_audit_log
    from app.tasks.feeds import _extract_base_reference

    existing = await db.execute(
        select(Standard).where(Standard.iso_reference == payload.iso_reference)
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError(
            f"A standard with reference '{payload.iso_reference}' already exists."
        )

    standard = Standard(
        iso_reference=payload.iso_reference,
        title=payload.title,
        standards_body=payload.standards_body,
        edition=payload.edition,
        tc_committee=payload.tc_committee,
        status=payload.status,
        published_date=payload.published_date,
        external_url=payload.external_url,
        base_reference=_extract_base_reference(payload.iso_reference),
        # source_feed_id and content_hash stay NULL — this standard has no feed origin
    )
    db.add(standard)
    await db.flush()

    history = StandardHistory(
        standard_id=standard.id,
        event_type=EventType.new,
        old_value=None,
        new_value={
            "iso_reference": standard.iso_reference,
            "title": standard.title,
            "standards_body": standard.standards_body,
            "edition": standard.edition,
            "tc_committee": standard.tc_committee,
            "status": standard.status.value,
            "published_date": str(standard.published_date) if standard.published_date else None,
        },
        source=EventSource.manual,
        triggered_by=actor_id,
        notes="Standard added manually",
    )
    db.add(history)

    await write_audit_log(
        db,
        action="standard.created",
        resource_type="standard",
        actor_id=actor_id,
        resource_id=standard.id,
        payload={"iso_reference": standard.iso_reference, "standards_body": standard.standards_body},
    )

    log.info("standard_created_manually", standard_id=str(standard.id), actor_id=str(actor_id))
    return standard

