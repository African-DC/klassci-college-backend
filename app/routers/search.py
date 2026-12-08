"""Administrative search: each provider requires its own existing read permission."""

from collections import Counter
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import dependencies
from app.core.dependencies import (
    TokenData,
    get_current_user,
    get_tenant_db,
)
from app.core.exceptions import PermissionDeniedError
from app.models.academic import AcademicYear
from app.repositories.attendance_repository import count_class_absences
from app.repositories.enrollment_repository import count_current_review_enrollments
from app.repositories.event_spotlight_repository import (
    event_preview,
    event_reference,
    search_events,
)
from app.repositories.grades_repository import count_current_pending_evaluations
from app.repositories.receipt_spotlight_repository import (
    receipt_preview,
    receipt_reference,
    search_receipts,
)
from app.repositories.search_preview_repository import load_preview
from app.repositories.search_repository import (
    DIRECTORY_KINDS,
    search_classes,
    search_enrollments,
    search_parents,
    search_strict_directories,
    search_students,
    search_teachers,
)
from app.repositories.search_totals import count_totals
from app.schemas.search import (
    PreviewRequest,
    SearchKind,
    SearchPreview,
    SearchRequest,
    SearchResponse,
    SearchResult,
    SpotlightSuggestions,
)
from app.services.fee_category_ledger import count_current_unpaid_fee_lines
from app.services.spotlight_capability import require_spotlight_remote
from app.services.spotlight_timing import SpotlightTiming

router = APIRouter(prefix="/admin/search", tags=["search"])


@router.post("", response_model=SearchResponse, dependencies=[Depends(require_spotlight_remote)])
async def search(
    response: Response,
    data: SearchRequest,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> SearchResponse:
    """Read-only search; a JSON body keeps pupil names out of URL access logs."""
    timing = SpotlightTiming(
        response,
        auth_ms=current_user.auth_duration_ms,
        tenant_gate_ms=current_user.tenant_gate_duration_ms,
        auth_checkout_ms=current_user.auth_checkout_ms,
        auth_identity_ms=current_user.auth_identity_ms,
    )
    reference = receipt_reference(data.q)
    if data.types == ["receipt"] or (data.types is None and reference is not None):
        granted = await dependencies.resolve_permissions(
            current_user, db, ("payments:read", "payments:read:all")
        )
        timing.mark("permissions")
        if "payments:read" not in granted:
            raise PermissionDeniedError("payments:read")
        response.headers["Cache-Control"] = "private, no-store"
        receipts = await search_receipts(
            db,
            reference if reference is not None else data.q.strip(),
            current_user.user_id,
            can_read_all="payments:read:all" in granted,
        )
        timing.mark("receipts")
        timing.finish()
        return SearchResponse(results=receipts)
    event = event_reference(data.q)
    if data.types == ["event"] or (data.types is None and event is not None):
        granted = await dependencies.resolve_permissions(current_user, db, ("timetable:read",))
        timing.mark("permissions")
        if "timetable:read" not in granted:
            raise PermissionDeniedError("timetable:read")
        response.headers["Cache-Control"] = "private, no-store"
        events = await search_events(db, event if event is not None else data.q.strip())
        timing.mark("events")
        timing.finish()
        return SearchResponse(results=events)
    granted = await dependencies.resolve_permissions(
        current_user, db, tuple(PREVIEW_PERMISSIONS.values())
    )
    timing.mark("permissions")
    if not granted:
        raise PermissionDeniedError(" ou ".join(PREVIEW_PERMISSIONS.values()))
    response.headers["Cache-Control"] = "private, no-store"
    query = " ".join(data.q.split())
    if len(query) < 2 or not any(char.isalnum() for char in query):
        timing.finish()
        return SearchResponse(results=[])
    # Phone digits match parents only for a caller who may read parents.
    parent_phone = PREVIEW_PERMISSIONS["parent"] in granted

    # AsyncSession is not safe to share between concurrently running tasks.
    requested = set(data.types) if data.types is not None else set(PREVIEW_PERMISSIONS)
    authorized = {
        kind
        for kind in requested
        if kind in PREVIEW_PERMISSIONS and PREVIEW_PERMISSIONS[kind] in granted
    }
    directories = authorized.intersection(DIRECTORY_KINDS)
    if len(directories) > 1 and any(char.isdigit() for char in query):
        if timing.enabled:
            grouped = await search_strict_directories(
                db,
                query,
                directories,
                include_class="class" in authorized,
                parent_phone=parent_phone,
                record=timing.record,
            )
        else:
            grouped = await search_strict_directories(
                db,
                query,
                directories,
                include_class="class" in authorized,
                parent_phone=parent_phone,
            )
        timing.mark("directories")
        combined = (
            grouped.get("student", [])
            + grouped.get("class", [])
            + grouped.get("teacher", [])
            + grouped.get("parent", [])
            + grouped.get("enrollment", [])
        )
        response_model = await _with_totals(db, query, combined, parent_phone=parent_phone)
        timing.mark("totals")
        timing.finish()
        return response_model
    results: list[SearchResult] = []
    if "student" in requested and PREVIEW_PERMISSIONS["student"] in granted:
        results.extend(await search_students(db, query))
        timing.mark("students")
    if "class" in requested and PREVIEW_PERMISSIONS["class"] in granted:
        results.extend(await search_classes(db, query))
        timing.mark("classes")
    if "teacher" in requested and PREVIEW_PERMISSIONS["teacher"] in granted:
        results.extend(await search_teachers(db, query))
        timing.mark("teachers")
    if "parent" in requested and PREVIEW_PERMISSIONS["parent"] in granted:
        results.extend(await search_parents(db, query, phone_match=parent_phone))
        timing.mark("parents")
    if "enrollment" in requested and PREVIEW_PERMISSIONS["enrollment"] in granted:
        results.extend(await search_enrollments(db, query))
        timing.mark("enrollments")
    response_model = await _with_totals(db, query, results, parent_phone=parent_phone)
    timing.mark("totals")
    timing.finish()
    return response_model


async def _with_totals(
    db: AsyncSession, query: str, results: list[SearchResult], *, parent_phone: bool
) -> SearchResponse:
    """Attach matching-row totals for each kind that returned results."""
    returned = dict(Counter(item.type for item in results))
    totals = await count_totals(db, query, returned, parent_phone=parent_phone) if returned else {}
    return SearchResponse(results=results, totals=totals)


PREVIEW_PERMISSIONS: dict[SearchKind, str] = {
    "student": "admin:students:read",
    "class": "admin:classes:read",
    "teacher": "admin:teachers:read",
    "parent": "admin:parents:read",
    "enrollment": "enrollments:read",
}


@router.post(
    "/preview",
    response_model=SearchPreview,
    dependencies=[Depends(require_spotlight_remote)],
)
async def preview(
    response: Response,
    data: PreviewRequest,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> SearchPreview:
    """Recheck the entity-specific permission before reading the requested ID."""
    if data.type == "receipt":
        granted = await dependencies.resolve_permissions(
            current_user, db, ("payments:read", "payments:read:all")
        )
        if "payments:read" not in granted:
            raise PermissionDeniedError("payments:read")
        response.headers["Cache-Control"] = "private, no-store"
        return await receipt_preview(
            db, data.id, current_user.user_id, can_read_all="payments:read:all" in granted
        )
    if data.type == "event":
        if not await dependencies.resolve_permission(current_user, db, "timetable:read"):
            raise PermissionDeniedError("timetable:read")
        response.headers["Cache-Control"] = "private, no-store"
        return await event_preview(db, data.id)
    permission = PREVIEW_PERMISSIONS[data.type]
    if not await dependencies.resolve_permission(current_user, db, permission):
        raise PermissionDeniedError(permission)
    response.headers["Cache-Control"] = "private, no-store"
    return await load_preview(db, data.type, data.id)


async def _unique_current_year_id(db: AsyncSession) -> int | None:
    stmt = select(AcademicYear.id).where(AcademicYear.is_current.is_(True)).limit(2)
    years = (await db.execute(stmt)).scalars().all()
    return years[0] if len(years) == 1 else None


@router.get(
    "/suggestions",
    response_model=SpotlightSuggestions,
    dependencies=[Depends(require_spotlight_remote)],
)
async def suggestions(
    response: Response,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> SpotlightSuggestions:
    """Small, tenant-local task aggregate with no student records."""
    timing = SpotlightTiming(
        response,
        auth_ms=current_user.auth_duration_ms,
        tenant_gate_ms=current_user.tenant_gate_duration_ms,
        auth_checkout_ms=current_user.auth_checkout_ms,
        auth_identity_ms=current_user.auth_identity_ms,
    )
    review_required = ("enrollments:read", "enrollments:validate")
    absence_required = ("attendance:read", "admin:students:read")
    grades_required = ("grades:read", "grades:write", "admin:students:read")
    finance_required = ("payments:read", "payments:read:all")
    granted = await dependencies.resolve_permissions(
        current_user, db, review_required + absence_required + grades_required + finance_required
    )
    timing.mark("permissions")
    can_review = set(review_required).issubset(granted)
    can_read_absences = set(absence_required).issubset(granted)
    can_read_grades = set(grades_required).issubset(granted)
    can_read_finance = set(finance_required).issubset(granted)
    if not (can_review or can_read_absences or can_read_grades or can_read_finance):
        raise PermissionDeniedError("Spotlight suggestions")
    response.headers["Cache-Control"] = "private, no-store"
    result = SpotlightSuggestions()
    # Reuse one fresh year read only when multiple authorized aggregates need it.
    # An unknown year must stay unknown; attendance is independent of the year.
    year_kwargs: dict[str, int] = {}
    year_known = True
    if sum((can_review, can_read_grades, can_read_finance)) > 1:
        year_id = await _unique_current_year_id(db)
        timing.mark("academic_year")
        year_known = year_id is not None
        if year_id is not None:
            year_kwargs["academic_year_id"] = year_id
    if can_review and year_known:
        result.enrollment_review_count = await count_current_review_enrollments(db, **year_kwargs)
        timing.mark("enrollments")
    if can_read_absences:
        # Abidjan is UTC year-round, consistent with the attendance history filter.
        result.attendance_absent_count = await count_class_absences(db, datetime.now(UTC).date())
        timing.mark("attendance")
    if can_read_grades and year_known:
        result.pending_evaluation_count = await count_current_pending_evaluations(db, **year_kwargs)
        timing.mark("grades")
    if can_read_finance and year_known:
        result.unpaid_fee_line_count = await count_current_unpaid_fee_lines(db, **year_kwargs)
        timing.mark("finance")
    timing.finish()
    return result
