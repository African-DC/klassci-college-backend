"""Bounded search over existing tenant-local indexes."""

from sqlalchemy import and_, case, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.names import compact, normalize
from app.models.academic import Class
from app.models.user import Student
from app.schemas.search import SearchResult

MAX_PER_PROVIDER = 10


def prefix(value: str) -> str:
    """Escape literal SQL LIKE metacharacters, then append a trailing wildcard."""
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def student_statement(query: str, limit: int):
    """Match name prefixes in either order, including compact compound names."""
    key = compact(query)
    words = normalize(query).split()
    predicates = [Student.enrollment_number == query]
    if key:
        predicates.extend(
            [
                Student.first_name_key.like(prefix(key), escape="!"),
                Student.last_name_key.like(prefix(key), escape="!"),
            ]
        )
    for split in range(1, len(words)):
        left, right = "".join(words[:split]), "".join(words[split:])
        predicates.extend(
            [
                and_(
                    Student.last_name_key.like(prefix(left), escape="!"),
                    Student.first_name_key.like(prefix(right), escape="!"),
                ),
                and_(
                    Student.first_name_key.like(prefix(left), escape="!"),
                    Student.last_name_key.like(prefix(right), escape="!"),
                ),
            ]
        )
    exact = case((Student.enrollment_number == query, 0), else_=1)
    return (
        select(Student.id, Student.first_name, Student.last_name, Student.enrollment_number)
        .where(Student.archived_at.is_(None), or_(*predicates))
        .order_by(exact, Student.last_name_key, Student.first_name_key, Student.id)
        .limit(limit)
    )


async def search_students(db: AsyncSession, query: str) -> list[SearchResult]:
    rows = (await db.execute(student_statement(query, MAX_PER_PROVIDER))).all()
    return [
        SearchResult(
            type="student",
            id=row.id,
            label=f"{row.last_name} {row.first_name}",
            subtitle=row.enrollment_number,
        )
        for row in rows
    ]


async def search_classes(db: AsyncSession, query: str) -> list[SearchResult]:
    stmt = (
        select(Class.id, Class.name)
        .where(Class.name.like(prefix(query), escape="!"))
        .order_by(case((Class.name == query, 0), else_=1), Class.name, Class.id)
        .limit(MAX_PER_PROVIDER)
    )
    rows = (await db.execute(stmt)).all()
    return [SearchResult(type="class", id=row.id, label=row.name) for row in rows]
