"""Bounded search over existing tenant-local indexes."""

from collections.abc import Callable
from time import perf_counter

from sqlalchemy import case, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.names import compact, normalize
from app.models.academic import AcademicYear, Class
from app.models.enrollment import CLOSED_STATUSES, Enrollment
from app.models.user import Parent, Student, TeacherProfile
from app.schemas.search import SearchKind, SearchResult
from app.services.search_class_aliases import class_prefixes
from app.services.search_predicates import (
    anchor_predicates,
    class_condition,
    current_class_name,
    current_year_flag,
    current_year_name,
    matricule_suffix_predicate,
    parent_phone_predicate,
    person_condition,
    phone_digits,
    prefix,
    student_exact_name_order,
    student_matricule_predicates,
)
from app.services.search_ranking import candidate_anchors, is_partial_matricule, rank_matches

MAX_PER_PROVIDER = 4
CANDIDATE_CAP = 32


def student_columns():
    """Projection shared by student statements: subtitle class, year and the current-year flag.

    The correlated scalars run only on the rows a bounded statement returns.
    """
    return (
        Student.id,
        Student.first_name,
        Student.last_name,
        Student.enrollment_number,
        current_class_name().label("class_name"),
        current_year_flag().label("current_year"),
        current_year_name().label("year_name"),
    )


def student_subtitle(
    class_name: str | None, matricule: str | None, *, year_name: str | None = None
) -> str | None:
    """« 6ème A · 2026-00412 », with the year after the class when it is not the current one."""
    parts = [part for part in (class_name, year_name, matricule) if part]
    return " · ".join(parts) or None


def _student_subtitle(row) -> str | None:
    """Subtitle for a student row: the year is shown only when the class is from another year."""
    year = None if row.current_year else row.year_name
    return student_subtitle(row.class_name, row.enrollment_number, year_name=year)


def _as_branch(statement):
    """Derived tables also work on SQLite, which rejects bare ORDER BY ... LIMIT in UNION ALL."""
    return select(*statement.subquery().c)


def _current_year_branch(condition, limit: int):
    """Current-year students, found from their enrollments.

    A common name can push a current-year namesake past the name branches' bound,
    so this branch starts from the current year's open enrollments instead. Each
    student has at most one enrollment per academic year, so no row repeats.
    """
    return (
        select(*student_columns())
        .select_from(Enrollment)
        .join(Student, Student.id == Enrollment.student_id)
        .join(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
        .where(
            AcademicYear.is_current.is_(True),
            Enrollment.status.not_in(CLOSED_STATUSES),
            Enrollment.archived_at.is_(None),
            Student.archived_at.is_(None),
            condition,
        )
        .order_by(Student.last_name_key, Student.first_name_key, Student.id)
        .limit(limit)
    )


def student_name_branches(query: str, limit: int) -> list:
    """Each branch is bounded by LIMIT and ordered on the index it reads.

    Name equality and prefix branches read ix_students_spotlight_last or
    ix_students_spotlight_first in their own order. Current-year rank is never
    part of the SQL order: the ranking reads it on the bounded set.
    """
    key = compact(query)
    base = select(*student_columns()).where(Student.archived_at.is_(None))
    by_last = base.order_by(Student.last_name_key, Student.first_name_key, Student.id)
    by_first = base.order_by(Student.first_name_key, Student.last_name_key, Student.id)
    branches = [
        base.where(Student.enrollment_number == query).limit(1),
        by_last.where(Student.last_name_key == key).limit(limit),
        by_first.where(Student.first_name_key == key).limit(limit),
        by_last.where(
            Student.last_name_key.like(prefix(key), escape="!"), Student.last_name_key != key
        ).limit(limit),
        by_first.where(
            Student.first_name_key.like(prefix(key), escape="!"), Student.first_name_key != key
        ).limit(limit),
    ]
    if is_partial_matricule(query):
        branches.append(
            base.where(
                Student.enrollment_number.like(prefix(query.strip()), escape="!"),
                Student.enrollment_number != query,
            )
            .order_by(Student.enrollment_number)
            .limit(limit)
        )
    branches.append(_current_year_branch(student_matricule_predicates(query), limit))
    return branches


def student_single_word_statement(query: str, limit: int):
    """One round trip: the bounded name branches, deduplicated before ranking."""
    return union_all(*(_as_branch(branch) for branch in student_name_branches(query, limit)))


def student_statement(query: str, limit: int, *, fuzzy: bool = False):
    """Several words or fuzzy candidates: one ordered SELECT plus the current-year branch."""
    exact = case((Student.enrollment_number == query, 0), else_=1)
    name_exact = student_exact_name_order(query)
    condition = (
        anchor_predicates(Student.first_name_key, Student.last_name_key, query, compact_keys=True)
        if fuzzy
        else student_matricule_predicates(query)
    )
    main = (
        select(*student_columns())
        .where(Student.archived_at.is_(None), condition)
        .order_by(exact, name_exact, Student.last_name_key, Student.first_name_key, Student.id)
        .limit(limit)
    )
    return union_all(_as_branch(main), _as_branch(_current_year_branch(condition, limit)))


def student_suffix_statement(query: str, limit: int):
    """Matricule suffix: a fallback that runs only when the prefix search found nothing.

    The leading wildcard reads every non-archived student row, so this statement is
    separate and bounded rather than an OR inside the prefix statements.
    """
    return (
        select(*student_columns())
        .where(Student.archived_at.is_(None), matricule_suffix_predicate(query))
        .order_by(Student.last_name_key, Student.first_name_key, Student.id)
        .limit(limit)
    )


async def ranked_rows(
    db: AsyncSession,
    query: str,
    exact_stmt,
    fuzzy_stmt,
    *,
    matricule: bool,
    suffix_stmt=None,
):
    """Prefix rows first. The suffix runs only when they are empty; fuzzy only if the strict set is short."""
    exact_rows = (await db.execute(exact_stmt)).all()
    if not exact_rows and suffix_stmt is not None:
        exact_rows = (await db.execute(suffix_stmt)).all()
    unique = {row.id: row for row in exact_rows}
    exact = rank_matches(query, list(unique.values()), matricule=matricule, strict=True)
    if len(exact) >= MAX_PER_PROVIDER or not candidate_anchors(query, compact_keys=True):
        return exact[:MAX_PER_PROVIDER]
    candidates = (await db.execute(fuzzy_stmt())).all()
    seen = {row.id for row in exact}
    approximate = rank_matches(
        query, [row for row in candidates if row.id not in seen], matricule=False, strict=False
    )
    return (exact + approximate)[:MAX_PER_PROVIDER]


def _student_suffix_for(query: str):
    return student_suffix_statement(query, CANDIDATE_CAP) if is_partial_matricule(query) else None


async def search_students(db: AsyncSession, query: str) -> list[SearchResult]:
    rows = await ranked_rows(
        db,
        query,
        student_single_word_statement(query, CANDIDATE_CAP)
        if len(normalize(query).split()) == 1
        else student_statement(query, CANDIDATE_CAP),
        lambda: student_statement(query, CANDIDATE_CAP, fuzzy=True),
        matricule=True,
        suffix_stmt=_student_suffix_for(query),
    )
    return [
        SearchResult(
            type="student",
            id=row.id,
            label=f"{row.last_name} {row.first_name}",
            subtitle=_student_subtitle(row),
        )
        for row in rows
    ]


def class_order(name, query: str, variants: tuple[str, ...]):
    return case((name == query, 0), (name.in_(variants), 1), else_=2)


def class_statement(query: str):
    variants = class_prefixes(query)
    return (
        select(Class.id, Class.name)
        .where(class_condition(query))
        .order_by(
            class_order(Class.name, query, variants),
            Class.name,
            Class.id,
        )
        .limit(MAX_PER_PROVIDER)
    )


async def search_classes(db: AsyncSession, query: str) -> list[SearchResult]:
    rows = (await db.execute(class_statement(query))).all()
    return [SearchResult(type="class", id=row.id, label=row.name) for row in rows]


def person_statement(
    model: type[Parent] | type[TeacherProfile],
    query: str,
    *,
    fuzzy: bool = False,
):
    """Indexed name prefixes and the existing name collation. Never a phone."""
    exact_name = case((or_(model.first_name == query, model.last_name == query), 0), else_=1)
    return (
        select(model.id, model.first_name, model.last_name)
        .where(
            model.archived_at.is_(None),
            person_condition(model, query, fuzzy=fuzzy),
        )
        .order_by(exact_name, model.last_name, model.first_name, model.id)
        .limit(CANDIDATE_CAP)
    )


def parent_phone_statement(query: str):
    """Parents whose stored phone holds these digits: its own bounded statement.

    Only for a phone typed alone and a caller who may read parents. It is never
    ORed into the name predicates.
    """
    return (
        select(Parent.id, Parent.first_name, Parent.last_name)
        .where(Parent.archived_at.is_(None), parent_phone_predicate(query))
        .order_by(Parent.last_name, Parent.first_name, Parent.id)
        .limit(CANDIDATE_CAP)
    )


def _person_results(query: str, kind: SearchKind, rows) -> list[SearchResult]:
    unique = {row.id: row for row in rows}
    ranked = rank_matches(query, list(unique.values()), matricule=False, strict=True)
    return [
        SearchResult(type=kind, id=row.id, label=f"{row.last_name} {row.first_name}")
        for row in ranked[:MAX_PER_PROVIDER]
    ]


async def search_teachers(db: AsyncSession, query: str) -> list[SearchResult]:
    rows = await ranked_rows(
        db,
        query,
        person_statement(TeacherProfile, query),
        lambda: person_statement(TeacherProfile, query, fuzzy=True),
        matricule=False,
    )
    return [
        SearchResult(type="teacher", id=row.id, label=f"{row.last_name} {row.first_name}")
        for row in rows
    ]


async def search_parents(
    db: AsyncSession, query: str, *, phone_match: bool = False
) -> list[SearchResult]:
    """A phone typed alone is one bounded statement, and only for a caller who may read parents."""
    if phone_match and phone_digits(query) is not None:
        rows = (await db.execute(parent_phone_statement(query))).all()
        return _person_results(query, "parent", rows)
    rows = await ranked_rows(
        db,
        query,
        person_statement(Parent, query),
        lambda: person_statement(Parent, query, fuzzy=True),
        matricule=False,
    )
    return [
        SearchResult(type="parent", id=row.id, label=f"{row.last_name} {row.first_name}")
        for row in rows
    ]


def enrollment_statement(query: str, *, fuzzy: bool = False, suffix: bool = False):
    """Current-year records only; no fee, payment or contact information."""
    if fuzzy:
        condition = anchor_predicates(
            Student.first_name_key, Student.last_name_key, query, compact_keys=True
        )
    elif suffix:
        condition = matricule_suffix_predicate(query)
    else:
        condition = student_matricule_predicates(query)
    return (
        select(
            Enrollment.id,
            Student.first_name,
            Student.last_name,
            Student.enrollment_number,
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
            condition,
        )
        .order_by(
            case((Student.enrollment_number == query, 0), else_=1),
            student_exact_name_order(query),
            Student.last_name_key,
            Student.first_name_key,
            Enrollment.id,
        )
        .limit(CANDIDATE_CAP)
    )


async def search_enrollments(db: AsyncSession, query: str) -> list[SearchResult]:
    rows = await ranked_rows(
        db,
        query,
        enrollment_statement(query),
        lambda: enrollment_statement(query, fuzzy=True),
        matricule=True,
        suffix_stmt=enrollment_statement(query, suffix=True)
        if is_partial_matricule(query)
        else None,
    )
    return [
        SearchResult(
            type="enrollment",
            id=row.id,
            label=f"{row.last_name} {row.first_name}",
            subtitle=f"{row.class_name} · {row.year_name}",
        )
        for row in rows
    ]


DIRECTORY_KINDS: tuple[SearchKind, ...] = ("student", "teacher", "parent", "enrollment")


def _directory_statement(kind: SearchKind, query: str, *, parent_phone: bool):
    """The provider's own statement for one kind of the digit batch."""
    if kind == "student":
        if len(normalize(query).split()) == 1:
            return student_single_word_statement(query, CANDIDATE_CAP)
        return student_statement(query, CANDIDATE_CAP)
    if kind == "enrollment":
        return enrollment_statement(query)
    if kind == "parent" and parent_phone and phone_digits(query) is not None:
        return parent_phone_statement(query)
    model = Parent if kind == "parent" else TeacherProfile
    return person_statement(model, query)


def _directory_branch(kind: SearchKind, statement):
    source = statement.subquery()
    return select(
        literal(kind).label("kind"),
        source.c.id,
        source.c.first_name,
        source.c.last_name,
        source.c.get("enrollment_number", literal(None)).label("enrollment_number"),
        source.c.get("class_name", literal(None)).label("class_name"),
        source.c.get("year_name", literal(None)).label("year_name"),
        source.c.get("current_year", literal(0)).label("current_year"),
        literal(0).label("class_position"),
    )


def _class_directory_branch(query: str):
    # Number only the four already selected classes, using the original SQL
    # collation/order. UNION ALL itself does not guarantee branch order.
    source = class_statement(query).subquery()
    position = func.row_number().over(
        order_by=(
            class_order(source.c.name, query, class_prefixes(query)),
            source.c.name,
            source.c.id,
        )
    )
    return select(
        literal("class").label("kind"),
        source.c.id,
        literal(None).label("first_name"),
        literal(None).label("last_name"),
        literal(None).label("enrollment_number"),
        source.c.name.label("class_name"),
        literal(None).label("year_name"),
        literal(0).label("current_year"),
        position.label("class_position"),
    )


def _union(branches):
    return union_all(*branches) if len(branches) > 1 else branches[0]


async def _matricule_suffix_rows(db: AsyncSession, query: str, rows, kinds: set[SearchKind]):
    """Run the suffix only for matricule kinds the prefix batch left empty; one statement."""
    if not is_partial_matricule(query):
        return []
    missing = [
        kind
        for kind in ("student", "enrollment")
        if kind in kinds and not any(row.kind == kind for row in rows)
    ]
    if not missing:
        return []
    statements = {
        "student": student_suffix_statement(query, CANDIDATE_CAP),
        "enrollment": enrollment_statement(query, suffix=True),
    }
    branches = [_directory_branch(kind, statements[kind]) for kind in missing]
    return (await db.execute(_union(branches))).all()


async def search_strict_directories(
    db: AsyncSession,
    query: str,
    kinds: set[SearchKind],
    *,
    include_class: bool = False,
    parent_phone: bool = False,
    record: Callable[[str, float], None] | None = None,
) -> dict[SearchKind, list[SearchResult]]:
    """Batch strict candidates for digit queries, preserving each provider's cap.

    Digit queries never activate the fuzzy fallback. Each authorized branch keeps
    its existing SQL filters, ordering and limit inside a derived table. The
    matricule suffix runs as one extra statement, only when the prefix batch left
    a matricule kind empty. `parent_phone` is only passed for a caller who may
    read parents.
    """
    if not any(char.isdigit() for char in query):
        raise ValueError("Strict directory batching requires a digit query")
    started = perf_counter() if record is not None else 0.0
    branches = [
        _directory_branch(kind, _directory_statement(kind, query, parent_phone=parent_phone))
        for kind in DIRECTORY_KINDS
        if kind in kinds
    ]
    if include_class:
        branches.append(_class_directory_branch(query))
    if not branches:
        return {}
    statement = _union(branches)
    if record is not None:
        record("directory_build", (perf_counter() - started) * 1000)
        started = perf_counter()
    rows = (await db.execute(statement)).all()
    rows = [*rows, *await _matricule_suffix_rows(db, query, rows, kinds)]
    if record is not None:
        record("directory_sql", (perf_counter() - started) * 1000)
        started = perf_counter()
    grouped: dict[SearchKind, list[SearchResult]] = {}
    for kind in DIRECTORY_KINDS:
        if kind not in kinds:
            continue
        unique = {row.id: row for row in rows if row.kind == kind}
        ranked = rank_matches(
            query,
            list(unique.values()),
            matricule=kind in ("student", "enrollment"),
            strict=True,
        )[:MAX_PER_PROVIDER]
        results = []
        for row in ranked:
            subtitle = None
            if kind == "student":
                subtitle = _student_subtitle(row)
            elif kind == "enrollment":
                subtitle = f"{row.class_name} · {row.year_name}"
            results.append(
                SearchResult(
                    type=kind,
                    id=row.id,
                    label=f"{row.last_name} {row.first_name}",
                    subtitle=subtitle,
                )
            )
        grouped[kind] = results
    if include_class:
        class_rows = sorted(
            (row for row in rows if row.kind == "class"),
            key=lambda row: row.class_position,
        )
        grouped["class"] = [
            SearchResult(type="class", id=row.id, label=row.class_name) for row in class_rows
        ]
    if record is not None:
        record("directory_rank", (perf_counter() - started) * 1000)
    return grouped
