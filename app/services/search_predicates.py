"""SQL predicates shared by the Spotlight providers and their bounded totals.

Each condition is written once. A total therefore counts exactly the rows its
provider can return, and the two cannot drift apart.
"""

from sqlalchemy import and_, case, false, func, or_, select

from app.core.names import compact, normalize
from app.models.academic import AcademicYear, Class
from app.models.enrollment import CLOSED_STATUSES, Enrollment
from app.models.user import Parent, Student
from app.repositories.enrollment_in_force import in_force_order
from app.services.search_class_aliases import class_prefixes
from app.services.search_ranking import candidate_anchors, is_partial_matricule

# A phone typed alone is matched on its digits only from this many digits: fewer
# digits would match far too many parents for a name-oriented search.
MIN_PHONE_DIGITS = 8
_PHONE_SEPARATORS = (" ", "-", ".", "/", "(", ")", "+")
_PHONE_CHARS = frozenset("0123456789" + "".join(_PHONE_SEPARATORS))
_COUNTRY_CODES = ("00225", "225")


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


def student_matricule_predicates(query: str):
    """Admin student and enrollment matching, with partial matricules by prefix.

    Three or more digits also match the matricule prefix, which uses the unique
    enrollment_number index. The matricule suffix is never ORed in here: a B-tree
    cannot serve `%digits`, so it is a separate, bounded fallback (see
    `matricule_suffix_predicate`). Two digits or fewer stay exact.
    """
    if not is_partial_matricule(query):
        return student_predicates(query)
    return or_(
        student_predicates(query),
        Student.enrollment_number.like(prefix(query.strip()), escape="!"),
    )


def matricule_suffix_predicate(query: str):
    """`%digits` for a query of 3+ digits alone; never true for anything else.

    Leading-wildcard LIKE reads every non-archived student row, and LIMIT caps the
    rows returned, not the rows read. Callers run it only after the prefix search
    found nothing, as a separate statement.
    """
    if not is_partial_matricule(query):
        return false()
    return Student.enrollment_number.like(f"%{query.strip()}")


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


def _in_force_enrollment(*columns):
    """The enrollment in force for the correlated student, one row, as a subquery.

    Same rule as `enrollment_in_force.get_enrollment_in_force`: a rejected or
    cancelled enrollment never counts, and `in_force_order()` picks the winner.
    Archived enrollments are also excluded, as the search has always done.
    """
    return (
        select(*columns)
        .select_from(Enrollment)
        .join(AcademicYear, AcademicYear.id == Enrollment.academic_year_id)
        .join(Class, Class.id == Enrollment.class_id)
        .where(
            Enrollment.student_id == Student.id,
            Enrollment.archived_at.is_(None),
            Enrollment.status.not_in(CLOSED_STATUSES),
        )
        .order_by(*in_force_order())
        .limit(1)
        .correlate(Student)
    )


def current_class_name():
    """Class of the in-force enrollment (scalar: never fans out rows)."""
    return _in_force_enrollment(Class.name).scalar_subquery()


def current_year_name():
    """Academic year name of the in-force enrollment, shown when it is not the current one."""
    return _in_force_enrollment(AcademicYear.name).scalar_subquery()


def current_year_flag():
    """1 when the in-force enrollment belongs to the current academic year, else 0."""
    return case(
        (_in_force_enrollment(AcademicYear.is_current).scalar_subquery().is_(True), 1), else_=0
    )


def anchor_predicates(first, last, query: str, *, compact_keys: bool):
    anchors = candidate_anchors(query, compact_keys=compact_keys)
    if not anchors:
        return false()
    return or_(
        *(column.like(prefix(anchor), escape="!") for anchor in anchors for column in (first, last))
    )


def phone_digits(query: str) -> str | None:
    """Digits to look for in a stored phone, or None when the query is not a phone.

    A phone is a query made only of digits and separators, with at least
    MIN_PHONE_DIGITS digits. The country code is dropped when what remains is still
    a full number, so `+225 07 00 00 00 00`, `225 07 00 00 00 00`, `00225 0700000000`
    and the local `0700000000` all look for the same ten digits.
    """
    if not query or any(char not in _PHONE_CHARS for char in query):
        return None
    digits = "".join(char for char in query if char.isdigit())
    if len(digits) < MIN_PHONE_DIGITS:
        return None
    for code in _COUNTRY_CODES:
        remainder = digits[len(code) :]
        if digits.startswith(code) and len(remainder) >= MIN_PHONE_DIGITS:
            return remainder
    return digits


def parent_phone_predicate(query: str):
    """Digits of the query contained in the digits of a stored phone, or false().

    Stored phones are free text (spaces, dashes, the leading +), so the separators
    are removed in SQL first. The scan is over parents and is not indexed: it runs
    only as its own statement, for a caller who may read parents.
    """
    digits = phone_digits(query)
    if digits is None:
        return false()
    stored = Parent.phone
    for separator in _PHONE_SEPARATORS:
        stored = func.replace(stored, separator, "")
    return stored.like(f"%{digits}%")


def person_condition(model, query: str, *, fuzzy: bool = False):
    """Teacher or parent name prefixes, in either order. Phones are never part of it."""
    if fuzzy:
        return anchor_predicates(model.first_name, model.last_name, query, compact_keys=False)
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
    return or_(*predicates)


def class_condition(query: str):
    return or_(*(Class.name.like(prefix(value), escape="!") for value in class_prefixes(query)))
