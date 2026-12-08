"""Router créances : balance âgée des familles."""

from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_tenant_db, require_permission
from app.routers._pdf_helpers import binary_response, pdf_response
from app.schemas.receivables import AgingResponse, AgingScope
from app.services.receivables.aging_export import export_aging
from app.services.receivables.aging_report import aging_report

router = APIRouter(prefix="/admin/receivables", tags=["receivables"])

# Même droit que le suivi des échéanciers : un solde calculé sur une seule
# caisse ferait passer pour débitrice une famille qui a payé à une autre.


@router.get("/aging", response_model=AgingResponse, summary="Balance âgée des familles")
async def get_aging(
    academic_year_id: int = Query(..., gt=0),
    class_id: int | None = Query(None, gt=0),
    search: str = Query("", max_length=100),
    scope: AgingScope = Query("overdue"),
    bounds: str | None = Query(None, max_length=40, description="Jours croissants : 30,60,90"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _: None = require_permission("payments:read:all"),
    db: AsyncSession = Depends(get_tenant_db),
) -> AgingResponse:
    """Reste à payer par ancienneté d'échéance, dossiers les plus anciens d'abord."""
    return await aging_report(
        db,
        academic_year_id=academic_year_id,
        class_id=class_id,
        search=search,
        scope=scope,
        bounds=bounds,
        page=page,
        size=size,
    )


@router.get("/aging/export", summary="Exporter la balance âgée (Excel ou PDF)")
async def export_aging_document(
    academic_year_id: int = Query(..., gt=0),
    class_id: int | None = Query(None, gt=0),
    search: str = Query("", max_length=100),
    scope: AgingScope = Query("overdue"),
    bounds: str | None = Query(None, max_length=40),
    export_format: Literal["pdf", "xlsx"] = Query("pdf", alias="format"),
    _: None = require_permission("payments:read:all"),
    db: AsyncSession = Depends(get_tenant_db),
) -> Response:
    """Toutes les lignes du filtre, pas seulement la page affichée."""

    async def make_document() -> bytes:
        return await export_aging(
            db,
            academic_year_id=academic_year_id,
            class_id=class_id,
            search=search,
            scope=scope,
            bounds=bounds,
            export_format=export_format,
        )

    filename = f"balance-agee-{academic_year_id}.{export_format}"
    if export_format == "xlsx":
        return await binary_response(
            make_document,
            filename=filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            error_context="balance âgée (Excel)",
            disposition="attachment",
        )
    return await pdf_response(
        make_document,
        filename=filename,
        error_context="balance âgée (PDF)",
        disposition="attachment",
    )
