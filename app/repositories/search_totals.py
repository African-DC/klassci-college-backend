"""Bounded totals for Spotlight: how many rows match, for each returned kind.

Each count reuses the provider's own condition and stops at TOTAL_CAP rows, so
the work stays bounded: a value equal to TOTAL_CAP means "that many or more".
One UNION ALL covers all returned kinds, so the totals cost a single round trip.
"""

from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import AcademicYear, Class
from app.models.enrollment import Enrollment
from app.models.user import Parent, Student, TeacherProfile
from app.schemas.search import SearchKind
from app.services.search_predicates import (
    class_condition,
    person_condition,
    student_matricule_predicates,
)

TOTAL_CAP = 1000
TOTAL_KINDS: tuple[SearchKind, ...] = ("student", "class", "teacher", "parent", "enrollment")


def _matching_ids(kind: SearchKind, query: str, *, parent_phone: bool):
    if kind == "student":
        return select(Student.id).where(
            Student.archived_at.is_(None), student_matricule_predicates(query)
        )
    if kind == "class":
        return select(Class.id).where(class_condition(query))
    if kind == "enrollment":
        return (
            select(Enrollment.id)
            .join(Student, Student.id == Enrollment.student_id)
            .join(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
            .where(
                Enrollment.archived_at.is_(None),
                Student.archived_at.is_(None),
                AcademicYear.is_current.is_(True),
                student_matricule_predicates(query),
            )
        )
    model = Parent if kind == "parent" else TeacherProfile
    return select(model.id).where(
        model.archived_at.is_(None),
        person_condition(model, query, phone_match=kind == "parent" and parent_phone),
    )


def _kind_count(kind: SearchKind, query: str, *, parent_phone: bool):
    bounded = _matching_ids(kind, query, parent_phone=parent_phone).limit(TOTAL_CAP).subquery()
    return select(literal(kind).label("kind"), func.count().label("total")).select_from(bounded)


async def count_totals(
    db: AsyncSession,
    query: str,
    returned: dict[SearchKind, int],
    *,
    parent_phone: bool,
) -> dict[SearchKind, int]:
    """Totals for the kinds that returned results, never below what was returned.

    A fuzzy match is not a strict match, so a kind with only approximate hits
    reports at least the number returned rather than a strict count of zero.
    """
    kinds = [kind for kind in TOTAL_KINDS if returned.get(kind)]
    if not kinds:
        return {}
    branches = [_kind_count(kind, query, parent_phone=parent_phone) for kind in kinds]
    statement = union_all(*branches) if len(branches) > 1 else branches[0]
    counted = {row.kind: int(row.total) for row in (await db.execute(statement)).all()}
    return {kind: max(counted.get(kind, 0), returned[kind]) for kind in kinds}
