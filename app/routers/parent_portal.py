"""Router portail parent — endpoints /parent."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import TokenData, get_current_user, get_tenant_db, require_role
from app.core.exceptions import PermissionDeniedError
from app.repositories.family_receipt_repository import parent_receipt_preview
from app.repositories.family_spotlight_repository import (
    parent_suggestions,
    search_parent_records,
)
from app.routers._pdf_helpers import pdf_response
from app.schemas.family_spotlight import (
    FamilyReceiptRequest,
    FamilySearchRequest,
    FamilySearchResponse,
    FamilySearchResult,
    FamilySuggestionsResponse,
)
from app.schemas.parent_portal import (
    ChildBulletinsResponse,
    ChildFeesResponse,
    ChildGradesResponse,
    ChildrenListResponse,
    ChildTimetableResponse,
    ParentDashboardResponse,
)
from app.services import parent_portal_service
from app.services.payments.receipt import get_family_receipt_pdf
from app.services.spotlight_capability import require_spotlight_remote

router = APIRouter(
    prefix="/parent",
    tags=["parent-portal"],
    dependencies=[require_role("parent", "admin", "director")],
)


@router.post(
    "/search",
    response_model=FamilySearchResponse,
    dependencies=[Depends(require_spotlight_remote)],
)
async def search_my_records(
    data: FamilySearchRequest,
    response: Response,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> FamilySearchResponse:
    if current_user.auth_method != "jwt":
        raise PermissionDeniedError("Family Spotlight")
    response.headers["Cache-Control"] = "private, no-store"
    return await search_parent_records(db, current_user.user_id, data.q)


@router.post(
    "/search/receipt",
    response_model=FamilySearchResult,
    dependencies=[Depends(require_spotlight_remote)],
)
async def get_my_receipt_preview(
    data: FamilyReceiptRequest,
    response: Response,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> FamilySearchResult:
    if current_user.auth_method != "jwt":
        raise PermissionDeniedError("Family Spotlight")
    response.headers["Cache-Control"] = "private, no-store"
    return await parent_receipt_preview(db, current_user.user_id, data.id)


@router.post("/search/receipt/pdf", dependencies=[Depends(require_spotlight_remote)])
async def download_my_receipt(
    data: FamilyReceiptRequest,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> Response:
    if current_user.auth_method != "jwt":
        raise PermissionDeniedError("Family Spotlight")
    response = await pdf_response(
        lambda: get_family_receipt_pdf(db, current_user.user_id, data.id, parent=True),
        filename=f"recu-{data.id}.pdf",
        error_context="reçu familial",
        disposition="attachment",
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get(
    "/search/suggestions",
    response_model=FamilySuggestionsResponse,
    dependencies=[Depends(require_spotlight_remote)],
)
async def get_my_search_suggestions(
    response: Response,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> FamilySuggestionsResponse:
    if current_user.auth_method != "jwt":
        raise PermissionDeniedError("Family Spotlight")
    response.headers["Cache-Control"] = "private, no-store"
    return await parent_suggestions(db, current_user.user_id, datetime.now(UTC).date())


@router.get("/dashboard", response_model=ParentDashboardResponse)
async def get_dashboard(
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> ParentDashboardResponse:
    """Dashboard parent : enfants liés avec moyenne, absences, frais restants."""
    return await parent_portal_service.get_dashboard(db, current_user.user_id)


@router.get("/children", response_model=ChildrenListResponse)
async def list_children(
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> ChildrenListResponse:
    """Liste les enfants inscrits du parent connecté."""
    return await parent_portal_service.list_children(db, current_user.user_id)


@router.get("/children/{student_id}/grades", response_model=ChildGradesResponse)
async def get_child_grades(
    student_id: int,
    trimester: int | None = Query(None, ge=1, le=3),
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> ChildGradesResponse:
    """Retourne les notes d'un enfant du parent connecté."""
    return await parent_portal_service.get_child_grades(
        db, current_user.user_id, student_id, trimester=trimester
    )


@router.get("/children/{student_id}/fees", response_model=ChildFeesResponse)
async def get_child_fees(
    student_id: int,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> ChildFeesResponse:
    """Retourne les frais d'un enfant du parent connecté."""
    return await parent_portal_service.get_child_fees(db, current_user.user_id, student_id)


@router.get("/children/{student_id}/bulletins", response_model=ChildBulletinsResponse)
async def get_child_bulletins(
    student_id: int,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> ChildBulletinsResponse:
    """Retourne les bulletins publiés d'un enfant du parent connecté."""
    return await parent_portal_service.get_child_bulletins(db, current_user.user_id, student_id)


@router.get("/children/{student_id}/bulletins/{bulletin_id}/pdf")
async def get_child_bulletin_pdf(
    student_id: int,
    bulletin_id: int,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> Response:
    """PDF d'un bulletin publie d'un enfant du parent connecte.

    Pas de `require_permission("reports:read")` ici : ce droit ouvre les
    bulletins de toute l'ecole. La garde est le lien de filiation, verifie
    dans le service.
    """
    return await pdf_response(
        lambda: parent_portal_service.get_child_bulletin_pdf(
            db, current_user.user_id, student_id, bulletin_id
        ),
        filename=f"bulletin_{bulletin_id}.pdf",
        error_context=f"bulletin {bulletin_id}",
    )


@router.get("/children/{student_id}/timetable", response_model=ChildTimetableResponse)
async def get_child_timetable(
    student_id: int,
    current_user: TokenData = Depends(get_current_user),
    db: AsyncSession = Depends(get_tenant_db),
) -> ChildTimetableResponse:
    """Retourne l'emploi du temps de la classe d'un enfant du parent connecté."""
    return await parent_portal_service.get_child_timetable(db, current_user.user_id, student_id)
