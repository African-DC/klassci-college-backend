"""Receipt search must not bypass the cashier boundary."""

from datetime import datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.core.exceptions import NotFoundError
from app.models.fee import Payment
from app.repositories.receipt_spotlight_repository import (
    receipt_preview,
    receipt_reference,
    search_receipts,
)


def test_receipt_reference() -> None:
    assert receipt_reference("reçu ABC-1") == "ABC-1"
    assert receipt_reference("REC-123") == "REC-123"
    assert receipt_reference("Kouassi") is None


async def test_receipt_scope_and_status() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            fixtures = [(1, 101, "completed"), (2, 102, "completed"), (3, 101, "cancelled")]
            for i, cashier, status in fixtures:
                db.add(
                    Payment(
                        id=i,
                        reference=f"REC-TEST-{i}",
                        amount=100,
                        method="cash",
                        status=status,
                        received_by=cashier,
                        created_at=datetime(2026, 10, 1),
                    )
                )
            await db.commit()
            own = await search_receipts(db, "REC-TEST", 101, can_read_all=False)
            assert [row.id for row in own] == [1]
            all_rows = await search_receipts(db, "REC-TEST", 101, can_read_all=True)
            assert {row.id for row in all_rows} == {1, 2}
            assert await search_receipts(db, "REC-TEST-%", 101, can_read_all=True) == []
            with pytest.raises(NotFoundError):
                await receipt_preview(db, 2, 101, can_read_all=False)
            with pytest.raises(NotFoundError):
                await receipt_preview(db, 3, 101, can_read_all=True)
            preview = await receipt_preview(db, 1, 101, can_read_all=False)
            assert preview.label == "Reçu · REC-TEST-1"
            assert [field.label for field in preview.fields] == [
                "Référence",
                "Date du versement",
                "Statut",
            ]
    finally:
        await engine.dispose()
