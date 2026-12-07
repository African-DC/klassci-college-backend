"""Actual event projection and year boundaries."""

from datetime import date, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.core.exceptions import NotFoundError
from app.models.academic import AcademicYear
from app.models.timetable import ScheduleEvent
from app.repositories.event_spotlight_repository import (
    event_preview,
    event_reference,
    search_events,
)


def test_event_reference() -> None:
    assert event_reference("événements") == ""
    assert event_reference("evenement Récréation") == "Récréation"
    assert event_reference("Kouassi") is None


async def test_event_search_excludes_other_years_and_escapes_prefix() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            for year in (1, 2):
                db.add(
                    AcademicYear(
                        id=year,
                        name=f"202{year}-202{year + 1}",
                        start_date=date(2020 + year, 9, 1),
                        end_date=date(2021 + year, 7, 1),
                        is_current=year == 1,
                    )
                )
            await db.flush()
            for year in (1, 2):
                db.add(
                    ScheduleEvent(
                        id=year,
                        academic_year_id=year,
                        title=f"Pause {year}",
                        category="recess",
                        day="monday",
                        start_time=time(10),
                        end_time=time(10, 15),
                        blocks_courses=True,
                    )
                )
            await db.commit()
            assert [row.id for row in await search_events(db, "Pause")] == [1]
            assert await search_events(db, "Pause %") == []
            assert [row.id for row in await search_events(db, "")] == [1]
            preview = await event_preview(db, 1)
            assert preview.fields[1].value == "Lundi · 10:00–10:15"
            with pytest.raises(NotFoundError):
                await event_preview(db, 2)
    finally:
        await engine.dispose()
