"""Export de la balance âgée : périmètre affiché, puis document."""

from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.receivables import AgingScope
from app.services._school_settings_helper import load_school_settings_for_pdf
from app.services.installments.overview_export import scope_labels
from app.services.receivables.aging_documents import generate_aging_pdf, generate_aging_xlsx
from app.services.receivables.aging_report import aging_report

_POPULATIONS: dict[AgingScope, str] = {
    "overdue": "Familles en retard",
    "todo": "Familles à contacter",
    "waiting": "Promesses et rappels en cours",
    "disputed": "Créances contestées",
    "open": "Toutes les familles redevables",
}


async def export_aging(
    db: AsyncSession,
    *,
    academic_year_id: int,
    class_id: int | None,
    search: str,
    scope: AgingScope,
    bounds: str | None,
    export_format: Literal["pdf", "xlsx"],
) -> bytes:
    """Toutes les lignes du filtre, avec les totaux de l'écran."""
    year, class_name = await scope_labels(db, academic_year_id, class_id)
    data = await aging_report(
        db,
        academic_year_id=academic_year_id,
        class_id=class_id,
        search=search,
        scope=scope,
        bounds=bounds,
        size=None,
    )
    meta = [
        f"Année scolaire {year}",
        f"Classe : {class_name or 'Toutes les classes'} · {_POPULATIONS[scope]}"
        + (f" · Recherche : {search}" if search else ""),
        f"Édité le {data.computed_at:%d/%m/%Y à %H:%M} · Montants en FCFA",
    ]
    school = await load_school_settings_for_pdf(db)
    render = generate_aging_xlsx if export_format == "xlsx" else generate_aging_pdf
    return render(data, school, meta=meta)
