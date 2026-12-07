"""Class abbreviations are explicit, bounded and preserve section identity."""

import pytest
from sqlalchemy.dialects import mysql

from app.repositories.search_repository import class_statement
from app.services.search_class_aliases import class_prefixes


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("6e A", "6ème a"),
        ("6emeA", "sixième a"),
        ("3e 2", "troisième 2"),
        ("2nde C", "seconde c"),
        ("1re D", "première d"),
        ("Tle C", "terminale c"),
    ],
)
def test_school_aliases(query: str, expected: str) -> None:
    variants = class_prefixes(query)
    assert expected in variants
    assert query in variants
    assert len(variants) <= 13


def test_arbitrary_word_or_wildcard_is_not_expanded() -> None:
    assert class_prefixes("terminalisation") == ("terminalisation",)
    assert class_prefixes("Kouassi") == ("Kouassi",)
    sql = str(
        class_statement("A%_").compile(
            dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "A!%" in sql
    assert "LIMIT 4" in sql


def test_sections_are_not_removed() -> None:
    variants = class_prefixes("6e B")
    assert "6ème b" in variants
    assert "6ème" not in variants
    assert "6ème a" not in variants
