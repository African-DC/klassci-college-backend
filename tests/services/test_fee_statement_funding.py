"""The individual fee statement identifies the historical institutional payer."""

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import fee_statement_service
from app.services.pdf.fee_statement import _payment_rows


@pytest.mark.asyncio
async def test_statement_preserves_historical_funding_name(monkeypatch):
    payment = SimpleNamespace(
        id=1,
        created_at=datetime(2026, 12, 7),
        method="institutional_funding",
        funding_organization_name="Mairie historique",
        reference="REF-1",
        amount=Decimal("60000"),
        status="pending",
    )
    monkeypatch.setattr(
        fee_statement_service.repo,
        "get_payments_by_enrollment_id",
        AsyncMock(return_value=[payment]),
    )
    rows = await fee_statement_service._build_payments_section(AsyncMock(), 1)
    assert rows[0]["funding_organization_name"] == "Mairie historique"
    rendered = _payment_rows(rows)[0]
    assert rendered[2] == "Prise en charge · Mairie historique"
    assert rendered[5]["value"] == "pending"


@pytest.mark.parametrize(
    ("method", "name", "expected"),
    [
        ("cash", None, "Espèces"),
        ("institutional_funding", None, "Prise en charge"),
        ("institutional_funding", "Mairie", "Prise en charge · Mairie"),
    ],
)
def test_statement_method_label_with_optional_funder(method, name, expected):
    assert _payment_rows([{"method": method, "funding_organization_name": name}])[0][2] == expected


@pytest.mark.asyncio
async def test_statement_drops_funder_name_outside_institutional_funding(monkeypatch):
    payment = SimpleNamespace(
        id=2,
        created_at=datetime(2026, 12, 7),
        method="cash",
        funding_organization_name="Ancien financeur",
        reference=None,
        amount=Decimal("1000"),
        status="completed",
    )
    monkeypatch.setattr(
        fee_statement_service.repo,
        "get_payments_by_enrollment_id",
        AsyncMock(return_value=[payment]),
    )
    rows = await fee_statement_service._build_payments_section(AsyncMock(), 2)
    assert rows[0]["funding_organization_name"] is None
    assert _payment_rows(rows)[0][2] == "Espèces"
