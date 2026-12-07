"""Bounded search over existing tenant-local indexes."""

from collections.abc import Callable
from time import perf_counter

from sqlalchemy import and_, case, false, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.names import compact, normalize
from app.models.academic import AcademicYear, Class
from app.models.enrollment import Enrollment
from app.models.user import Parent, Student, TeacherProfile
from app.schemas.search import SearchKind, SearchResult
from app.services.search_class_aliases import class_prefixes
from app.services.search_ranking import candidate_anchors, rank_matches

MAX_PER_PROVIDER = 4
CANDIDATE_CAP = 32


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


def student_exact_name_order(query: str):
    key = compact(query)
    words = normalize(query).split()
    full_names = []
    for split in range(1, len(words)):
        left, right = "".join(words[:split]), "".join(words[split:])
        full_names.extend(
            [
                and_(Student.last_name_key == left, Student.first_name_key == right),
                and_(Student.first_name_key == left, Student.last_name_key == right),
            ]
        )
    single_name = or_(Student.first_name_key == key, Student.last_name_key == key)
    return case((or_(*full_names) if full_names else false(), 0), (single_name, 1), else_=2)


def student_statement(query: str, limit: int, *, fuzzy: bool = False):
    exact = case((Student.enrollment_number == query, 0), else_=1)
    name_exact = student_exact_name_order(query)
    condition = (
        anchor_predicates(Student.first_name_key, Student.last_name_key, query, compact_keys=True)
        if fuzzy
        else student_predicates(query)
    )
    return (
        select(Student.id, Student.first_name, Student.last_name, Student.enrollment_number)
        .where(Student.archived_at.is_(None), condition)
        .order_by(exact, name_exact, Student.last_name_key, Student.first_name_key, Student.id)
        .limit(limit)
    )


def student_single_word_statement(query: str, limit: int):
    """Bound each indexed branch before combining, instead of sorting a broad OR.

    Exact names get their own slots: a common prefix cannot crowd them out.
    Preserve the alphabetical tie-breaker on each branch. The outer query
    returns at most 1 + 4 * limit rows, deduplicated before ranking.
    """
    key = compact(query)
    base = select(Student.id, Student.first_name, Student.last_name, Student.enrollment_number)
    base = base.where(Student.archived_at.is_(None))
    ordered = base.order_by(Student.last_name_key, Student.first_name_key, Student.id)
    branches = [
        base.where(Student.enrollment_number == query).limit(1),
        ordered.where(Student.last_name_key == key).limit(limit),
        ordered.where(Student.first_name_key == key).limit(limit),
        ordered.where(
            Student.last_name_key.like(prefix(key), escape="!"), Student.last_name_key != key
        ).limit(limit),
        ordered.where(
            Student.first_name_key.like(prefix(key), escape="!"), Student.first_name_key != key
        ).limit(limit),
    ]
    # Derived tables also work on SQLite, which does not accept parenthesized
    # SELECT ... ORDER BY ... LIMIT operands directly inside UNION ALL.
    return union_all(*(select(*branch.subquery().c) for branch in branches))


def anchor_predicates(first, last, query: str, *, compact_keys: bool):
    anchors = candidate_anchors(query, compact_keys=compact_keys)
    if not anchors:
        return false()
    return or_(
        *(column.like(prefix(anchor), escape="!") for anchor in anchors for column in (first, last))
    )


async def ranked_rows(db: AsyncSession, query: str, exact_stmt, fuzzy_stmt, *, matricule: bool):
    """Only broaden if the strict result set does not fill the four slots."""
    exact_rows = (await db.execute(exact_stmt)).all()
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


async def search_students(db: AsyncSession, query: str) -> list[SearchResult]:
    rows = await ranked_rows(
        db,
        query,
        student_single_word_statement(query, CANDIDATE_CAP)
        if len(normalize(query).split()) == 1
        else student_statement(query, CANDIDATE_CAP),
        lambda: student_statement(query, CANDIDATE_CAP, fuzzy=True),
        matricule=True,
    )
    return [
        SearchResult(
            type="student",
            id=row.id,
            label=f"{row.last_name} {row.first_name}",
            subtitle=row.enrollment_number,
        )
        for row in rows
    ]


def class_order(name, query: str, variants: tuple[str, ...]):
    return case((name == query, 0), (name.in_(variants), 1), else_=2)


def class_statement(query: str):
    variants = class_prefixes(query)
    return (
        select(Class.id, Class.name)
        .where(or_(*(Class.name.like(prefix(value), escape="!") for value in variants)))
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
    model: type[Parent] | type[TeacherProfile], query: str, *, fuzzy: bool = False
):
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
    condition = (
        anchor_predicates(model.first_name, model.last_name, query, compact_keys=False)
        if fuzzy
        else or_(*predicates)
    )
    exact_name = case((or_(model.first_name == query, model.last_name == query), 0), else_=1)
    return (
        select(model.id, model.first_name, model.last_name)
        .where(model.archived_at.is_(None), condition)
        .order_by(exact_name, model.last_name, model.first_name, model.id)
        .limit(CANDIDATE_CAP)
    )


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


async def search_parents(db: AsyncSession, query: str) -> list[SearchResult]:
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


def enrollment_statement(query: str, *, fuzzy: bool = False):
    """Current-year records only; no fee, payment or contact information."""
    condition = (
        anchor_predicates(Student.first_name_key, Student.last_name_key, query, compact_keys=True)
        if fuzzy
        else student_predicates(query)
    )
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


async def search_strict_directories(
    db: AsyncSession,
    query: str,
    kinds: set[SearchKind],
    *,
    include_class: bool = False,
    record: Callable[[str, float], None] | None = None,
) -> dict[SearchKind, list[SearchResult]]:
    """Batch strict candidates for digit queries, preserving each provider's cap.

    Digit queries never activate the fuzzy fallback. Each authorized branch
    keeps its existing SQL filters, ordering and limit inside a derived table.
    Rank separately, including deduplication of the student UNION branches.
    Optional authorized classes retain their SQL order within the bounded set.
    """
    if not any(char.isdigit() for char in query):
        raise ValueError("Strict directory batching requires a digit query")
    started = perf_counter() if record is not None else 0.0
    branches = []
    for kind in DIRECTORY_KINDS:
        if kind not in kinds:
            continue
        if kind == "student":
            stmt = (
                student_single_word_statement(query, CANDIDATE_CAP)
                if len(normalize(query).split()) == 1
                else student_statement(query, CANDIDATE_CAP)
            )
        elif kind == "enrollment":
            stmt = enrollment_statement(query)
        else:
            model = Parent if kind == "parent" else TeacherProfile
            stmt = person_statement(model, query)
        source = stmt.subquery()
        branches.append(
            select(
                literal(kind).label("kind"),
                source.c.id,
                source.c.first_name,
                source.c.last_name,
                source.c.get("enrollment_number", literal(None)).label("enrollment_number"),
                source.c.get("class_name", literal(None)).label("class_name"),
                source.c.get("year_name", literal(None)).label("year_name"),
                literal(0).label("class_position"),
            )
        )
    if include_class:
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
        branches.append(
            select(
                literal("class").label("kind"),
                source.c.id,
                literal(None).label("first_name"),
                literal(None).label("last_name"),
                literal(None).label("enrollment_number"),
                source.c.name.label("class_name"),
                literal(None).label("year_name"),
                position.label("class_position"),
            )
        )
    if not branches:
        return {}
    statement = union_all(*branches) if len(branches) > 1 else branches[0]
    if record is not None:
        record("directory_build", (perf_counter() - started) * 1000)
        started = perf_counter()
    rows = (await db.execute(statement)).all()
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
                subtitle = row.enrollment_number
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
