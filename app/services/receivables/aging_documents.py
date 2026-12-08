"""Balance âgée en Excel et en PDF, sans nouveau calcul financier."""

import io
from typing import Any

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from app.schemas.receivables import AgingAmounts, AgingResponse
from app.services.exports._workbook_branding import (
    set_widths,
    setup_printing,
    style_table_header,
    style_total_row,
    write_header,
)
from app.services.pdf import components as ui
from app.services.pdf._helpers import format_xof
from app.services.pdf.theme import PDFTheme

TITLE = "BALANCE ÂGÉE DES FAMILLES"
NOTE = (
    "Document interne de gestion. L'ancienneté part de l'échéance de la famille ; "
    "les versements soldent d'abord l'échéance la plus ancienne. Frais obligatoires "
    "seulement. Une prise en charge validée compte comme réglée par la famille."
)


def _amounts(row: AgingAmounts) -> list[float]:
    return [*row.buckets, row.overdue, row.not_due, row.unscheduled, row.remaining]


def _amount_headers(data: AgingResponse) -> list[str]:
    return [*data.bucket_labels, "Total échu", "Non échu", "Sans échéance", "Reste à payer"]


def _write_sheet(
    ws: Worksheet,
    school: dict[str, Any],
    *,
    meta: list[str],
    headers: list[str],
    rows: list[list[Any]],
    total: list[Any],
    text_columns: int,
) -> None:
    header = write_header(
        ws, school, title=TITLE, subtitle=ws.title, meta_lines=meta, width=len(headers)
    )
    for row_index, values in enumerate([headers, *rows, total], header):
        for col, value in enumerate(values, 1):
            cell = ws.cell(row_index, col, value)
            if isinstance(value, str):
                # Un nom importé qui commence par « = » reste un nom.
                cell.data_type = "s"
            elif isinstance(value, float):
                cell.number_format = '#,##0" F"'
            elif value is not None and not isinstance(value, int):
                cell.number_format = "DD/MM/YYYY"
    style_table_header(ws, header, len(headers), school)
    style_total_row(ws, header + len(rows) + 1, len(headers), school)
    set_widths(ws, [32] + [18] * (len(headers) - 1))
    ws.freeze_panes = ws.cell(header + 1, text_columns + 1).coordinate
    ws.auto_filter.ref = f"A{header}:{ws.cell(header + len(rows), len(headers)).coordinate}"
    setup_printing(ws, header_row=header)


def generate_aging_xlsx(data: AgingResponse, school: dict[str, Any], *, meta: list[str]) -> bytes:
    """Une feuille par élève, une feuille par classe, mêmes totaux."""
    wb = Workbook()
    students = wb.active
    assert students is not None
    students.title = "Par élève"
    lines = [*meta, NOTE]
    _write_sheet(
        students,
        school,
        meta=lines,
        headers=["Élève", "Matricule", "Classe", "Échu depuis", "Jours", *_amount_headers(data)],
        rows=[
            [
                r.student_name,
                r.matricule or "",
                r.class_name,
                r.oldest_due_date,
                r.days_overdue,
                *_amounts(r),
            ]
            for r in data.items
        ],
        total=["TOTAL", "", "", None, None, *_amounts(data.totals)],
        text_columns=1,
    )
    _write_sheet(
        wb.create_sheet("Par classe"),
        school,
        meta=lines,
        headers=["Classe", "Élèves", "En retard", *_amount_headers(data)],
        rows=[
            [c.class_name, c.enrollments, c.overdue_enrollments, *_amounts(c)]
            for c in data.by_class
        ],
        total=[
            "TOTAL",
            data.totals.enrollments,
            data.totals.overdue_enrollments,
            *_amounts(data.totals),
        ],
        text_columns=1,
    )
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _pdf_amounts(row: AgingAmounts) -> list[dict[str, str]]:
    return [{"value": format_xof(value), "type": "num"} for value in _amounts(row)]


def generate_aging_pdf(data: AgingResponse, school: dict[str, Any], *, meta: list[str]) -> bytes:
    from weasyprint import HTML  # import tardif : pdf_response traite GTK absent

    theme = PDFTheme.from_school(school)
    amount_count = len(_amount_headers(data))
    table = ui.premium_table(
        headers=[
            "Élève",
            "Classe",
            *({"label": label, "align": "right"} for label in _amount_headers(data)),
        ],
        rows=[[r.student_name, r.class_name, *_pdf_amounts(r)] for r in data.items],
        theme=theme,
        # Le nom se lit en premier ; les montants se partagent le reste.
        col_widths=["20%", "10%", *([f"{70 / amount_count:.2f}%"] * amount_count)],
        empty_message="Aucune créance ne correspond aux filtres.",
        total_row=["TOTAL", "", *_pdf_amounts(data.totals)] if data.items else None,
    )
    kpis = ui.kpis_row(
        cards=[
            {"label": "Élèves en retard", "value": str(data.totals.overdue_enrollments)},
            {"label": "Total échu", "value": format_xof(data.totals.overdue) + " F"},
            {"label": "Reste à payer", "value": format_xof(data.totals.remaining) + " F"},
        ],
        theme=theme,
    )
    html = f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
{ui.base_styles(theme, page_size="A4 landscape", margin="12mm", paginate=True)}
<style>
.pdf-table tr {{ break-inside: avoid; }}
</style></head>
<body>
{ui.page_decoration(theme=theme, watermark_text=school.get("school_name") or "")}
<div class="pdf-page-body">
{ui.premium_header(school, theme=theme, doc_type=TITLE, doc_subtitle=ui.esc(meta[0]))}
{ui.meta_banner(ui.esc(meta[1]), ui.esc(meta[2]), theme=theme)}
{kpis}
{table}
<p style="font-size:9px;color:#666;margin-top:12px">{ui.esc(NOTE)}</p>
{ui.premium_footer(school, theme=theme, note="État calculé à la date d'édition.")}
</div></body></html>"""
    return HTML(string=html).write_pdf()
