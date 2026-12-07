"""Recurring school event discovery, using the timetable read boundary."""

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.models.academic import AcademicYear, Class
from app.models.timetable import ScheduleEvent
from app.repositories.search_repository import prefix
from app.schemas.search import PreviewField, SearchPreview, SearchResult
from app.utils.timetable_days import JOURS_FR, day_value

_EVENT = re.compile(r"^év[ée]nements?(?:\s+|$)|^ev[ée]nements?(?:\s+|$)", re.IGNORECASE)


def event_reference(query: str) -> str | None:
    query = query.strip()
    match = _EVENT.match(query)
    return query[match.end() :].strip() if match else None


def _statement():
    return (
        select(
            ScheduleEvent.id,
            ScheduleEvent.title,
            ScheduleEvent.day,
            ScheduleEvent.start_time,
            ScheduleEvent.end_time,
            ScheduleEvent.blocks_courses,
            Class.name.label("class_name"),
        )
        .join(AcademicYear, AcademicYear.id == ScheduleEvent.academic_year_id)
        .outerjoin(Class, Class.id == ScheduleEvent.class_id)
        .where(AcademicYear.is_current.is_(True))
    )


def _period(row) -> str:
    day = JOURS_FR.get(day_value(row.day), day_value(row.day))
    return f"{day.capitalize()} · {row.start_time:%H:%M}–{row.end_time:%H:%M}"


async def search_events(db: AsyncSession, query: str) -> list[SearchResult]:
    stmt = _statement()
    if query:
        if not 2 <= len(query) <= 100 or not any(char.isalnum() for char in query):
            return []
        stmt = stmt.where(ScheduleEvent.title.like(prefix(query), escape="!"))
    stmt = stmt.order_by(ScheduleEvent.title, ScheduleEvent.id).limit(4)
    return [
        SearchResult(type="event", id=row.id, label=row.title, subtitle=_period(row))
        for row in (await db.execute(stmt)).all()
    ]


async def event_preview(db: AsyncSession, event_id: int) -> SearchPreview:
    row = (await db.execute(_statement().where(ScheduleEvent.id == event_id))).one_or_none()
    if row is None:
        raise NotFoundError("ScheduleEvent", event_id)
    return SearchPreview(
        type="event",
        id=row.id,
        label=row.title,
        fields=[
            PreviewField(label="Récurrence", value="Chaque semaine"),
            PreviewField(label="Créneau", value=_period(row)),
            PreviewField(label="Périmètre", value=row.class_name or "Tout l'établissement"),
            PreviewField(label="Bloque les cours", value="Oui" if row.blocks_courses else "Non"),
        ],
    )
