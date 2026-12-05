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
        if len(section) > 12:
            continue
        variants = [query]
        for spelling in group:
            if section:
                variants.extend((f"{spelling} {section}", f"{spelling}{section}"))
            else:
                variants.append(spelling)
        return tuple(dict.fromkeys(variants))
    return (query,)
