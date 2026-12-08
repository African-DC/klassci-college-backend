"""Relances et recouvrement sur le MySQL migré de la CI.

Ce que SQLite ignore : `FOR UPDATE`, `SKIP LOCKED`, les colonnes ENUM et JSON
posées par les migrations 0100 et 0102. Tout est annulé en fin de test.
"""

import os
from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine

from app.core.datetimes import utcnow_naive
from app.models.reminder import FeeReminder, ReminderChannel, ReminderStatus
from app.schemas.reminder import ReminderFilters
from app.services.reminders import queue
from app.services.reminders.policy import get_policy

pytestmark = pytest.mark.skipif(
    os.environ.get("CI") != "true" and os.environ.get("RUN_MYSQL_TESTS") != "1",
    reason="base MySQL migrée de test requise",
)


@pytest_asyncio.fixture
async def connection() -> AsyncIterator[AsyncConnection]:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as conn:
        transaction = await conn.begin()
        yield conn
        await transaction.rollback()
    await engine.dispose()


def _session(connection: AsyncConnection) -> AsyncSession:
    return AsyncSession(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )


@pytest.mark.asyncio
async def test_policy_is_created_once_then_locked(connection: AsyncConnection) -> None:
    async with _session(connection) as db:
        first = await get_policy(db)
        again = await get_policy(db, lock=True)

        assert first.id == again.id == 1
        assert again.auto_enabled is False


@pytest.mark.asyncio
async def test_preview_runs_on_an_empty_year(connection: AsyncConnection) -> None:
    async with _session(connection) as db:
        preview = await queue.preview(db, ReminderFilters(academic_year_id=999999))

        assert preview.students == 0


@pytest.mark.asyncio
async def test_a_reminder_round_trips_and_is_claimed(connection: AsyncConnection) -> None:
    await connection.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
    now = utcnow_naive()
    async with _session(connection) as db:
        db.add(
            FeeReminder(
                enrollment_id=1,
                parent_id=1,
                channel=ReminderChannel.WHATSAPP,
                amount=Decimal("1000"),
                frozen_content={"body": "é"},
                idempotency_key="college:reminder:test",
                next_attempt_at=now - timedelta(minutes=1),
                created_at=now,
            )
        )
        await db.flush()
        claimed = (
            await db.execute(
                select(FeeReminder)
                .where(FeeReminder.status == ReminderStatus.QUEUED)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).scalar_one()

        assert claimed.frozen_content == {"body": "é"}
        assert claimed.channel is ReminderChannel.WHATSAPP
    await connection.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
