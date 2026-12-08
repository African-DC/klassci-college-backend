"""Explicit Ivorian secondary-school grade aliases, without fuzzy SQL."""

import re

from app.core.names import normalize

# Only equivalent grade spellings, never a guessed class or academic year.
LEVEL_ALIASES = (
    ("6e", "6eme", "6ème", "sixième", "sixieme"),
    ("5e", "5eme", "5ème", "cinquième", "cinquieme"),
    ("4e", "4eme", "4ème", "quatrième", "quatrieme"),
    ("3e", "3eme", "3ème", "troisième", "troisieme"),
    ("2nde", "2de", "2e", "2eme", "2ème", "seconde"),
    ("1re", "1ere", "1ère", "1e", "première", "premiere"),
    ("tle", "term", "terminale"),
)
# Longer spellings first: "6eme A" must not be parsed as "6e" + "me A".
ALIASES = sorted(
    ((normalize(alias), group) for group in LEVEL_ALIASES for alias in group),
    key=lambda item: -len(item[0]),
)
# A bare collège number followed by a letter section ("6 A", "6A", "6a1") names the
# same grade as "6e A" or "6ème A". Digits alone never do: "412" is a matricule
# fragment, not a grade. Lycée numbers stay word-based: a bare "2" is ambiguous.
_BARE_COLLEGE_GRADE = re.compile(r"([3-6])\s*(?:eme|e)?\s*([a-z][0-9]?)")
_COLLEGE_GROUPS = {
    digit: next(group for group in LEVEL_ALIASES if group[0] == f"{digit}e") for digit in "3456"
}


def class_prefixes(query: str) -> tuple[str, ...]:
    """Expand only a recognized leading grade, keeping the requested section."""
    normalized = normalize(query)
    for alias, group in ALIASES:
        if not normalized.startswith(alias):
            continue
        remainder = normalized[len(alias) :]
        section = remainder.strip()
        # A compact suffix is accepted only for a one-letter/number section.
        # Do not interpret an arbitrary word starting with "term" as Terminale.
        if (
            remainder
            and not remainder.startswith(" ")
            and not re.fullmatch(r"[a-z][0-9]*|[0-9]+", section)
        ):
            continue
        if section and not re.fullmatch(r"[a-z0-9]+(?: [a-z0-9]+){0,2}", section):
            continue
        return _variants(query, group, section)
    bare = _BARE_COLLEGE_GRADE.fullmatch(normalized)
    if bare is not None:
        return _variants(query, _COLLEGE_GROUPS[bare.group(1)], bare.group(2))
    return (query,)


def _variants(query: str, group: tuple[str, ...], section: str) -> tuple[str, ...]:
    if len(section) > 12:
        return (query,)
    variants = [query]
    for spelling in group:
        if section:
            variants.extend((f"{spelling} {section}", f"{spelling}{section}"))
        else:
            variants.append(spelling)
    return tuple(dict.fromkeys(variants))
