"""CSV d'imputations : une ligne par part, sans dupliquer le montant du versement."""

import csv
import io
from decimal import Decimal

from app.core.exceptions import BusinessValidationError
from app.services.payments.journal_data import COMPLETED, PaymentsJournal


def _text(value: str | None) -> str:
    """Never let a user-provided name/reference become a spreadsheet formula."""
    value = value or ""
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def generate_payments_journal_csv(journal: PaymentsJournal) -> bytes:
    if journal.truncated_from is not None:
        raise BusinessValidationError(
            "Le journal CSV dépasse la limite de 5000 versements. Resserrez les filtres."
        )
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(
        [
            "Versement ID",
            "Date",
            "Élève ID",
            "Élève",
            "Matricule",
            "Classe ID",
            "Classe",
            "Année ID",
            "Année scolaire",
            "Financeur ID",
            "Financeur historique",
            "Moyen",
            "Référence",
            "Caissier",
            "Statut",
            "Catégorie ID",
            "Catégorie de frais",
            "Part imputée XOF",
            "Part validée XOF",
        ]
    )
    for line in journal.lines:
        # Reject broken historical allocations rather than export misleading totals.
        if sum((share.amount for share in line.fee_shares), Decimal("0")) != line.amount:
            raise BusinessValidationError(
                f"Le versement n° {line.id} présente une ventilation incohérente."
            )
        for share in line.fee_shares:
            writer.writerow(
                [
                    line.id,
                    line.created_at.isoformat(),
                    line.student_id,
                    _text(line.student_name),
                    _text(line.student_matricule),
                    line.class_id,
                    _text(line.class_name),
                    line.academic_year_id,
                    _text(line.academic_year_name),
                    line.funding_organization_id,
                    _text(line.funding_organization_name),
                    _text(line.method),
                    _text(line.reference),
                    _text(line.cashier),
                    _text(line.status),
                    share.category_id,
                    _text(share.category_name),
                    format(share.amount, "f"),
                    format(share.amount if line.status == COMPLETED else Decimal("0"), "f"),
                ]
            )
    return buffer.getvalue().encode("utf-8-sig")
