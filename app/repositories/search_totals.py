"""Bounded totals for Spotlight: how many rows match, for each returned kind.

A list that is not full is already complete, so its total is the number returned
and no query runs. A full list (MAX_PER_PROVIDER rows) is counted with the
provider's own predicate, stopped at TOTAL_CAP rows: a value equal to TOTAL_CAP
means "plus de 50". One UNION ALL covers the full kinds, so the counts cost a
single round trip. The matricule suffix is counted only when its own fallback
produced the list.
"""

from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import AcademicYear, Class
from app.models.enrollment import Enrollment
from app.models.user import Parent, Student, TeacherProfile
from app.repositories.search_repository import MAX_PER_PROVIDER
from app.schemas.search import SearchKind
from app.services.search_predicates import (
    class_condition,
    matricule_suffix_predicate,
    parent_phone_predicate,
    person_condition,
    phone_digits,
    student_matricule_predicates,
)
from app.services.search_ranking import is_partial_matricule

TOTAL_CAP = 50
TOTAL_KINDS: tuple[SearchKind, ...] = ("student", "class", "teacher", "parent", "enrollment")
SUFFIX_KINDS: tuple[SearchKind, ...] = ("student", "enrollment")


def _matching_ids(kind: SearchKind, query: str, *, parent_phone: bool, suffix: bool):
    """The same condition the provider runs for this kind, never a broader one."""
    if kind == "student":
        condition = (
            matricule_suffix_predicate(query) if suffix else student_matricule_predicates(query)
        )
        return select(Student.id).where(Student.archived_at.is_(None), condition)
    if kind == "class":
        return select(Class.id).where(class_condition(query))
    if kind == "enrollment":
        condition = (
            matricule_suffix_predicate(query) if suffix else student_matricule_predicates(query)
        )
        return (
            select(Enrollment.id)
            .join(Student, Student.id == Enrollment.student_id)
            .join(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
            .where(
                Enrollment.archived_at.is_(None),
                Student.archived_at.is_(None),
                AcademicYear.is_current.is_(True),
                condition,
            )
        )
    if kind == "parent" and parent_phone and phone_digits(query) is not None:
        return select(Parent.id).where(Parent.archived_at.is_(None), parent_phone_predicate(query))
    model = Parent if kind == "parent" else TeacherProfile
    return select(model.id).where(model.archived_at.is_(None), person_condition(model, query))


def _kind_count(kind: SearchKind, query: str, *, parent_phone: bool, suffix: bool):
    bounded = (
        _matching_ids(kind, query, parent_phone=parent_phone, suffix=suffix)
        .limit(TOTAL_CAP)
        .subquery()
    )
    return select(literal(kind).label("kind"), func.count().label("total")).select_from(bounded)


async def _count(
    db: AsyncSession,
    kinds: list[SearchKind],
    query: str,
    *,
    parent_phone: bool,
    suffix: bool,
) -> dict[SearchKind, int]:
    branches = [
        _kind_count(kind, query, parent_phone=parent_phone, suffix=suffix) for kind in kinds
    ]
    statement = union_all(*branches) if len(branches) > 1 else branches[0]
    return {row.kind: int(row.total) for row in (await db.execute(statement)).all()}


async def count_totals(
    db: AsyncSession,
    query: str,
    returned: dict[SearchKind, int],
    *,
    parent_phone: bool,
) -> dict[SearchKind, int]:
    """Totals for the kinds that returned results, never below what was returned."""
    kinds = [kind for kind in TOTAL_KINDS if returned.get(kind)]
    if not kinds:
        return {}
    totals = {kind: returned[kind] for kind in kinds}
    full = [kind for kind in kinds if returned[kind] >= MAX_PER_PROVIDER]
    if not full:
        return totals
    counted = await _count(db, full, query, parent_phone=parent_phone, suffix=False)
    for kind in full:
        totals[kind] = max(counted.get(kind, 0), returned[kind])
    # The prefix found nothing, so the list came from the suffix fallback.
    fallback = (
        [kind for kind in full if kind in SUFFIX_KINDS and not counted.get(kind)]
        if is_partial_matricule(query)
        else []
    )
    if fallback:
        suffix_counts = await _count(db, fallback, query, parent_phone=parent_phone, suffix=True)
        for kind in fallback:
            totals[kind] = max(suffix_counts.get(kind, 0), returned[kind])
    return totals
