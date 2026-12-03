"""Bounded search over existing tenant-local indexes."""

from sqlalchemy import and_, case, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.names import compact, normalize
from app.models.academic import AcademicYear, Class
from app.models.enrollment import Enrollment
from app.models.user import Parent, Student, TeacherProfile
from app.schemas.search import SearchResult

MAX_PER_PROVIDER = 4


def prefix(value: str) -> str:
    """Escape literal SQL LIKE metacharacters, then append a trailing wildcard."""
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def student_predicates(query: str):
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
    return or_(*predicates)


def student_statement(query: str, limit: int):
    exact = case((Student.enrollment_number == query, 0), else_=1)
    return (
        select(Student.id, Student.first_name, Student.last_name, Student.enrollment_number)
        .where(Student.archived_at.is_(None), student_predicates(query))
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


def person_statement(model: type[Parent] | type[TeacherProfile], query: str):
    """Use indexed name prefixes and MySQL's existing name collation."""
    words = query.split()
    predicates = [
        model.first_name.like(prefix(query), escape="!"),
        model.last_name.like(prefix(query), escape="!"),
    ]
    for split in range(1, len(words)):
        left, right = " ".join(words[:split]), " ".join(words[split:])
        predicates.extend(
            [
                and_(
                    model.last_name.like(prefix(left), escape="!"),
                    model.first_name.like(prefix(right), escape="!"),
                ),
                and_(
                    model.first_name.like(prefix(left), escape="!"),
                    model.last_name.like(prefix(right), escape="!"),
                ),
            ]
        )
    return (
        select(model.id, model.first_name, model.last_name)
        .where(model.archived_at.is_(None), or_(*predicates))
        .order_by(model.last_name, model.first_name, model.id)
        .limit(MAX_PER_PROVIDER)
    )


async def search_teachers(db: AsyncSession, query: str) -> list[SearchResult]:
    rows = (await db.execute(person_statement(TeacherProfile, query))).all()
    return [
        SearchResult(type="teacher", id=row.id, label=f"{row.last_name} {row.first_name}")
        for row in rows
    ]


async def search_parents(db: AsyncSession, query: str) -> list[SearchResult]:
    rows = (await db.execute(person_statement(Parent, query))).all()
    return [
        SearchResult(type="parent", id=row.id, label=f"{row.last_name} {row.first_name}")
        for row in rows
    ]


def enrollment_statement(query: str):
    """Current-year records only; no fee, payment or contact information."""
    return (
        select(
            Enrollment.id,
            Student.first_name,
            Student.last_name,
            Class.name.label("class_name"),
            AcademicYear.name.label("year_name"),
        )
        .join(Student, Student.id == Enrollment.student_id)
        .join(Class, Class.id == Enrollment.class_id)
        .join(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
        .where(
            Enrollment.archived_at.is_(None),
            Student.archived_at.is_(None),
            AcademicYear.is_current.is_(True),
            student_predicates(query),
        )
        .order_by(
            case((Student.enrollment_number == query, 0), else_=1),
            Student.last_name_key,
            Student.first_name_key,
            Enrollment.id,
        )
        .limit(MAX_PER_PROVIDER)
    )


async def search_enrollments(db: AsyncSession, query: str) -> list[SearchResult]:
    rows = (await db.execute(enrollment_statement(query))).all()
    return [
        SearchResult(
            type="enrollment",
            id=row.id,
            label=f"{row.last_name} {row.first_name}",
            subtitle=f"{row.class_name} · {row.year_name}",
        )
        for row in rows
    ]
