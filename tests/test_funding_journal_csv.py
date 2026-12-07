import csv
import io
from datetime import datetime
from decimal import Decimal

import pytest

from app.core.exceptions import BusinessValidationError
from app.services.exports.payments_journal_csv import generate_payments_journal_csv
from app.services.payments.journal_data import FeeShare, JournalLine, PaymentsJournal


def _journal(*, truncated_from: int | None = None) -> PaymentsJournal:
    lines = [
        JournalLine(
            id=i,
            created_at=datetime(2026, 12, 7),
            student_name="=FORMULE()",
            student_matricule="M01",
            fee_shares=(
                FeeShare("Scolarité", Decimal("40000"), 10),
                FeeShare("Tenue", Decimal("10000"), 20),
            ),
            method="institutional_funding",
            reference="+test",
            amount=Decimal("50000"),
            status=status,
            cashier="Caisse",
            funding_organization_id=42,
            funding_organization_name="Mairie historique",
            student_id=1,
            class_id=2,
            academic_year_id=3,
        )
        for i, status in enumerate(("completed", "pending", "cancelled"), 1)
    ]
    return PaymentsJournal(
        lines=lines,
        by_method=[],
        by_cashier=[],
        total_encaisse=Decimal("50000"),
        counts_by_status={status: 1 for status in ("completed", "pending", "cancelled")},
        period_label="Jour",
        filters_label="",
        scope_label="Ma caisse",
        issued_at=datetime(2026, 12, 7),
        truncated_from=truncated_from,
    )


def test_csv_allocation_totals_and_historical_identity() -> None:
    result = generate_payments_journal_csv(_journal())
    rows = list(csv.DictReader(io.StringIO(result.decode("utf-8-sig")), delimiter=";"))
    assert len(rows) == 6
    assert sum(Decimal(row["Part validée XOF"]) for row in rows) == 50000
    assert {row["Catégorie ID"] for row in rows} == {"10", "20"}
    assert {row["Financeur ID"] for row in rows} == {"42"}
    assert {row["Financeur historique"] for row in rows} == {"Mairie historique"}
    assert all(row["Élève"].startswith("'=") and row["Référence"].startswith("'+") for row in rows)
    assert all(row["Part validée XOF"] == "0" for row in rows if row["Statut"] != "completed")


def test_csv_refuses_silent_truncation() -> None:
    with pytest.raises(BusinessValidationError):
        generate_payments_journal_csv(_journal(truncated_from=6000))
