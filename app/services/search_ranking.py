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
    key = compact(query)
    first, last = compact(first_name), compact(last_name)
    if not key:
        return 0
    names = [first, last, first + last, last + first]
    if key in names[2:]:
        return 100
    if key in names[:2]:
        return 98
    if any(name.startswith(key) for name in names):
        return 95
    if not candidate_anchors(query, compact_keys=True):
        return 0
    return min(89, round(max((fuzz.ratio(key, name) for name in names if name), default=0)))


def rank_matches(query: str, rows, *, matricule: bool, strict: bool):
    """Exact identifiers outrank full names, name prefixes and fuzzy matches."""
    scored = []
    for row in rows:
        number = getattr(row, "enrollment_number", None) if matricule else None
        if number and number.casefold() == query.casefold():
            score = 110
        else:
            score = name_score(query, row.first_name, row.last_name)
        # SQL strict matches include prefixes of each name component (e.g.
        # KOUA JE, which need not prefix the concatenated normalized name).
        if strict or score >= FUZZY_THRESHOLD:
            scored.append((score, row))
    scored.sort(
        key=lambda entry: (
            -entry[0],
            compact(entry[1].last_name),
            compact(entry[1].first_name),
            entry[1].id,
        )
    )
    return [row for _, row in scored]
