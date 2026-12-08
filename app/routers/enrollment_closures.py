"""Router des inscriptions closes : rapport de contrôle, en lecture seule."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_tenant_db, require_permission
from app.schemas.enrollment_closure import ClosedEnrollmentPaymentsReport
from app.services import enrollment_closure_report

router = APIRouter(prefix="/admin/enrollment-closures", tags=["admin", "payments"])


@router.get(
    "/with-payments",
    response_model=ClosedEnrollmentPaymentsReport,
    summary="Inscriptions closes qui gardent des versements encaissés",
)
async def get_closed_enrollments_with_payments(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _: None = require_permission("payments:read:all"),
    db: AsyncSession = Depends(get_tenant_db),
) -> ClosedEnrollmentPaymentsReport:
    """Lecture seule : rien n'est corrigé ici."""
    return await enrollment_closure_report.closed_enrollments_with_payments(
        db, page=page, size=size
    )
