"""Minimal receipt discovery with the same cashier boundary as the journal."""

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.models.fee import Payment, PaymentStatus
from app.repositories.search_repository import prefix
from app.schemas.search import PreviewField, SearchPreview, SearchResult
from app.services.payments.scope import cashier_scope

_RECEIPT_PREFIX = re.compile(r"^(?:reçu|recu|reçus|recus)\s+", re.IGNORECASE)


def receipt_reference(query: str) -> str | None:
    query = query.strip()
    match = _RECEIPT_PREFIX.match(query)
    if match:
        return query[match.end() :].strip()
    if query.lower().startswith(("rec-", "recu-")):
        return query
    return None


def _receipt_statement(user_id: int, *, can_read_all: bool):
    stmt = select(Payment.id, Payment.reference, Payment.created_at).where(
        Payment.status == PaymentStatus.COMPLETED,
        Payment.reference.is_not(None),
    )
    cashier = cashier_scope(
        requested_received_by=None, can_read_all=can_read_all, current_user_id=user_id
    )
    if cashier is not None:
        stmt = stmt.where(Payment.received_by == cashier)
    return stmt


async def search_receipts(
    db: AsyncSession, reference: str, user_id: int, *, can_read_all: bool
) -> list[SearchResult]:
    if not 2 <= len(reference) <= 100 or not any(c.isalnum() for c in reference):
        return []
    stmt = (
        _receipt_statement(user_id, can_read_all=can_read_all)
        .where(Payment.reference.like(prefix(reference), escape="!"))
        .order_by((Payment.reference == reference).desc(), Payment.id.desc())
        .limit(4)
    )
    return [
        SearchResult(
            type="receipt",
            id=row.id,
            label=f"Reçu · {row.reference}",
            subtitle=row.created_at.date().isoformat(),
        )
        for row in (await db.execute(stmt)).all()
    ]


async def receipt_preview(
    db: AsyncSession, payment_id: int, user_id: int, *, can_read_all: bool
) -> SearchPreview:
    stmt = _receipt_statement(user_id, can_read_all=can_read_all).where(Payment.id == payment_id)
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise NotFoundError("Receipt", payment_id)
    return SearchPreview(
        type="receipt",
        id=row.id,
        label=f"Reçu · {row.reference}",
        fields=[
            PreviewField(label="Référence", value=row.reference),
            PreviewField(label="Date du versement", value=row.created_at.date().isoformat()),
            PreviewField(label="Statut", value="Encaissé"),
        ],
    )
