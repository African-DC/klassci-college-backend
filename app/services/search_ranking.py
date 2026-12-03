"""Deterministic relevance for small, permission-filtered candidate sets."""

from rapidfuzz import fuzz

from app.core.names import compact, normalize

FUZZY_THRESHOLD = 82


def candidate_anchors(query: str, *, compact_keys: bool) -> tuple[str, ...]:
    """At most four indexed prefixes; never an unrestricted or contains search.

    Fuzzy recall is deliberately partial: a candidate needs an intact first
    two characters of a name of at least five letters. Digits disable fuzzy
    matching so an incorrect matricule is not silently treated as a name.
    """
    if any(char.isdigit() for char in query):
        return ()
    words = normalize(query).split() if compact_keys else query.split()
    anchors = [word[:2] for word in words if len(compact(word)) >= 5 and word[:2].isalpha()]
    return tuple(dict.fromkeys(anchors))[:4]


def name_score(query: str, first_name: str, last_name: str) -> int:
    return _name_score(
        compact(query),
        compact(first_name),
        compact(last_name),
        bool(candidate_anchors(query, compact_keys=True)),
    )


def _name_score(key: str, first: str, last: str, allow_fuzzy: bool) -> int:
    if not key:
        return 0
    names = [first, last, first + last, last + first]
    if key in names[2:]:
        return 100
    if key in names[:2]:
        return 98
    if any(name.startswith(key) for name in names):
        return 95
    if not allow_fuzzy:
        return 0
    return min(89, round(max((fuzz.ratio(key, name) for name in names if name), default=0)))


def rank_matches(query: str, rows, *, matricule: bool, strict: bool):
    """Exact identifiers outrank full names, name prefixes and fuzzy matches."""
    scored = []
    key = compact(query)
    folded = query.casefold()
    allow_fuzzy = bool(candidate_anchors(query, compact_keys=True))
    for row in rows:
        first, last = compact(row.first_name), compact(row.last_name)
        number = getattr(row, "enrollment_number", None) if matricule else None
        if number and number.casefold() == folded:
            score = 110
        else:
            score = _name_score(key, first, last, allow_fuzzy)
        # SQL strict matches include prefixes of each name component (e.g.
        # KOUA JE, which need not prefix the concatenated normalized name).
        if strict or score >= FUZZY_THRESHOLD:
            scored.append((-score, last, first, row.id, row))
    scored.sort(key=lambda entry: entry[:4])
    return [row for _, _, _, _, row in scored]
