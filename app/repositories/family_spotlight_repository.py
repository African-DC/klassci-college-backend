"""Family search constrained to the existing portal ownership relationships."""

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import PermissionDeniedError
from app.models.academic import AcademicYear, Subject
from app.models.grade import Bulletin, Evaluation, Grade
from app.models.user import Parent, ParentStudent, Student
from app.repositories.search_repository import prefix, student_exact_name_order, student_predicates
from app.schemas.family_spotlight import FamilySearchResponse, FamilySearchResult

LIMIT = 4


def _query(value: str) -> str:
    value = " ".join(value.split())
    return value if len(value) >= 2 and any(char.isalnum() for char in value) else ""


async def search_parent_records(db: AsyncSession, user_id: int, query: str) -> FamilySearchResponse:
    identity = select(Parent.id).where(Parent.user_id == user_id, Parent.archived_at.is_(None))
    parent_id = (await db.execute(identity)).scalar_one_or_none()
    if parent_id is None:
        raise PermissionDeniedError("Family Spotlight")
    query = _query(query)
    if not query:
        return FamilySearchResponse(results=[])

    stmt = (
        select(Student.id, Student.first_name, Student.last_name)
        .join(ParentStudent, ParentStudent.student_id == Student.id)
        .where(
            ParentStudent.parent_id == parent_id,
            Student.archived_at.is_(None),
            student_predicates(query),
        )
        .order_by(
            (Student.enrollment_number == query).desc(),
            student_exact_name_order(query),
            Student.last_name_key,
            Student.first_name_key,
            Student.id,
        )
        .limit(LIMIT)
    )
    rows = (await db.execute(stmt)).all()
    results = [
        FamilySearchResult(type="child", id=row.id, label=f"{row.last_name} {row.first_name}")
        for row in rows
    ]
    return FamilySearchResponse(results=results)


async def search_student_records(
    db: AsyncSession, user_id: int, query: str
) -> FamilySearchResponse:
    identity = select(Student.id).where(Student.user_id == user_id, Student.archived_at.is_(None))
    student_id = (await db.execute(identity)).scalar_one_or_none()
    if student_id is None:
        raise PermissionDeniedError("Family Spotlight")
    query = _query(query)
    if not query:
        return FamilySearchResponse(results=[])

    evaluations = (
        select(Evaluation.id, Evaluation.title, Subject.name, Evaluation.trimester)
        .join(Grade, Grade.evaluation_id == Evaluation.id)
        .join(Subject, Subject.id == Evaluation.subject_id)
        .where(
            Grade.student_id == student_id,
            or_(
                Evaluation.title.like(prefix(query), escape="!"),
                Subject.name.like(prefix(query), escape="!"),
            ),
        )
        .distinct()
        .order_by(Evaluation.id.desc())
        .limit(LIMIT)
    )
    rows = (await db.execute(evaluations)).all()
    results = [
        FamilySearchResult(
            type="evaluation",
            id=row.id,
            label=row.title,
            subtitle=f"{row.name} · Trimestre {row.trimester}",
        )
        for row in rows
    ]

    # Only the existence of an already published bulletin, as in the portal.
    # Never select its average, rank, mention, file URL or withholding amount.
    label = query.casefold()
    bulletin_query = query
    if "bulletin".startswith(label) or label == "bulletins":
        bulletin_query = ""
    elif label.startswith("bulletin "):
        bulletin_query = query[9:].strip()
    elif label.startswith("bulletins "):
        bulletin_query = query[10:].strip()
    bulletins = (
        select(Bulletin.id, Bulletin.trimester, AcademicYear.name)
        .join(AcademicYear, AcademicYear.id == Bulletin.academic_year_id)
        .where(
            Bulletin.student_id == student_id,
            Bulletin.is_published.is_(True),
            AcademicYear.name.like(prefix(bulletin_query), escape="!"),
        )
        .order_by(Bulletin.academic_year_id.desc(), Bulletin.trimester.desc(), Bulletin.id.desc())
        .limit(LIMIT)
    )
    bulletin_rows = (await db.execute(bulletins)).all()
    results.extend(
        FamilySearchResult(
            type="bulletin",
            id=row.id,
            label=f"Bulletin · Trimestre {row.trimester}",
            subtitle=row.name,
        )
        for row in bulletin_rows
    )
    return FamilySearchResponse(results=results)
