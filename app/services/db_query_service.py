"""Preview arbitrary SQL without executing it; run only fixed read-only diagnostics."""

import logging
import re
import time
from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.elements import TextClause

from app.core.config import settings
from app.core.database import SYSTEM_DATABASES, tenant_database_url
from app.core.exceptions import PermissionDeniedError
from app.core.log_safety import log_safe
from app.services.tenants._engine import short_lived_engine

logger = logging.getLogger("klassci.audit")

_DANGER_PATTERNS = [
    (re.compile(r"\bDROP[ \t]+(TABLE|DATABASE|INDEX|VIEW)\b", re.IGNORECASE), "DROP_STATEMENT"),
    (re.compile(r"\bTRUNCATE\b", re.IGNORECASE), "TRUNCATE_STATEMENT"),
    (re.compile(r"\bALTER[ \t]+TABLE\b", re.IGNORECASE), "ALTER_TABLE"),
    (re.compile(r"\bGRANT\b", re.IGNORECASE), "GRANT_STATEMENT"),
    (re.compile(r"\bREVOKE\b", re.IGNORECASE), "REVOKE_STATEMENT"),
]
# Use bounded fixed-width whitespace classes (no `\s+\s*` overlap) to avoid
# polynomial backtracking on adversarial SQL inputs.
_WHERE_LESS_DELETE = re.compile(r"\bDELETE[ \t]+FROM[ \t]+\w+[ \t]*(?:;|$)", re.IGNORECASE)
_UPDATE_HEADER = re.compile(r"\bUPDATE[ \t]+\w+[ \t]+SET\b", re.IGNORECASE)


def _update_without_where(sql: str) -> bool:
    # Preserve the existing heuristic (not a SQL parser). Inspect only the
    # header and the next two characters, never backtrack over the SET body.
    if "WHERE" in sql.upper():
        return False
    for match in _UPDATE_HEADER.finditer(sql):
        end = match.end()
        if end + 1 < len(sql) and sql[end] in " \t" and sql[end + 1] != ";":
            return True
    return False


# Écrire le nom d'un élève sans écrire sa clé de recherche le rend introuvable.
#
# `students.last_name_key` et `first_name_key` portent la forme comparable du
# nom, celle qu'interroge la détection de doublon. Le modèle les maintient à
# chaque écriture ORM. L'aperçu avertit si une correction SQL envisagée
# hors de l'application contourne ce validateur. Un
# `UPDATE students SET last_name = ...` laisse la clé sur l'ancienne
# orthographe : l'élève devient invisible à la détection, donc recréable en
# double, avec une seconde ardoise que personne ne rapprochera de la première.
#
# La frontière de mot distingue `last_name` de `last_name_key` : `_` est un
# caractère de mot, donc `\blast_name\b` ne trouve rien dans `last_name_key`.
#
# On ne regarde QUE la partie qui écrit — la clause `SET`, ou la liste de
# colonnes d'un `INSERT`. Chercher dans l'énoncé entier faisait crier
# l'avertissement sur `UPDATE students SET archived_at = NOW() WHERE last_name
# = 'KOUASSI'`, où le nom est une condition et non une écriture : le conseil
# « posez aussi last_name_key » y était activement nuisible. Un avertissement
# qui se trompe sur une forme courante cesse d'être lu, et emporte avec lui les
# fois où il a raison.
_NAME_COLUMNS = (("last_name", "last_name_key"), ("first_name", "first_name_key"))


def _without_comments(sql: str) -> str:
    """Retire les commentaires SQL, en un seul passage de gauche à droite.

    Les commentaires sont retirés avant analyse : une clé citée en commentaire
    désamorçait l'avertissement, et un `UPDATE` commenté le déclenchait.

    Écrit à la main plutôt qu'en expression régulière, et pas par goût : un
    `/\\*.*?\\*/` paresseux devient quadratique sur un commentaire jamais fermé.
    Mesuré sur `"/*" + "a/*" * n` — 2 secondes à n = 12800, contre 0,05 ms ici.
    Cette console prend du texte fourni par un humain : le rendre lent à volonté
    est un déni de service, et le fichier mettait déjà en garde contre cette
    classe de défaut sur ses autres motifs.
    """
    morceaux: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        if sql.startswith("--", i):
            fin = sql.find("\n", i)
            i = n if fin == -1 else fin
        elif sql.startswith("/*", i):
            fin = sql.find("*/", i + 2)
            i = n if fin == -1 else fin + 2
            morceaux.append(" ")
        else:
            suivant = i
            while suivant < n and not (
                sql.startswith("--", suivant) or sql.startswith("/*", suivant)
            ):
                suivant += 1
            morceaux.append(sql[i:suivant])
            i = suivant
    return "".join(morceaux)


#: `\s` et non `[ \t]` : un saut de ligne entre `UPDATE` et le nom de table est
#: courant dès qu'une requête est mise en forme.
_UPDATE_SET = re.compile(
    r"\bUPDATE\s+`?students`?\s+SET\s+(?P<ecriture>.*?)(?:\bWHERE\b|\bORDER\s+BY\b|\bLIMIT\b|;|$)",
    re.IGNORECASE | re.DOTALL,
)
#: `REPLACE INTO` écrit comme `INSERT INTO`, et se faisait oublier.
_INSERT_COLUMNS = re.compile(
    r"\b(?:INSERT|REPLACE)\s+INTO\s+`?students`?\s*\((?P<ecriture>[^)]*)\)",
    re.IGNORECASE | re.DOTALL,
)


def _written_columns(sql: str) -> str | None:
    """La partie de la requête qui ÉCRIT des colonnes de `students`, ou rien.

    Rien ne veut dire : cette requête n'écrit pas dans `students`. Un `SELECT`,
    un `DELETE`, ou une écriture dans une autre table n'ont pas de clé à tenir.
    """
    nu = _without_comments(sql)
    for motif in (_UPDATE_SET, _INSERT_COLUMNS):
        trouve = motif.search(nu)
        if trouve is not None:
            return trouve.group("ecriture")
    return None


def _stale_search_keys(sql: str) -> list[str]:
    """Colonnes de nom écrites sans leur clé — vide si la requête est saine."""
    ecriture = _written_columns(sql)
    if ecriture is None:
        return []
    return [
        name
        for name, key in _NAME_COLUMNS
        if re.search(rf"\b{name}\b", ecriture, re.IGNORECASE)
        and not re.search(rf"\b{key}\b", ecriture, re.IGNORECASE)
    ]


def analyse_sql(sql: str) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    for pattern, code in _DANGER_PATTERNS:
        if pattern.search(sql):
            warnings.append({"code": code, "message": f"{code} detected", "severity": "danger"})
    if _WHERE_LESS_DELETE.search(sql):
        warnings.append(
            {
                "code": "DELETE_WITHOUT_WHERE",
                "message": "DELETE statement without a WHERE clause — full table wipe",
                "severity": "danger",
            }
        )
    if _update_without_where(sql):
        warnings.append(
            {
                "code": "UPDATE_WITHOUT_WHERE",
                "message": "UPDATE statement without a WHERE clause — every row affected",
                "severity": "danger",
            }
        )
    stale = _stale_search_keys(sql)
    if stale:
        columns = ", ".join(f"{name} (without {name}_key)" for name in stale)
        warnings.append(
            {
                "code": "STUDENT_NAME_WITHOUT_SEARCH_KEY",
                "message": (
                    f"Writing {columns} leaves the duplicate-detection key stale: the "
                    "student becomes unfindable by name, so a second record can be created "
                    "for the same person. Set the *_key column in the same statement, to "
                    "the value app.core.names.compact() would produce."
                ),
                "severity": "danger",
            }
        )
    return warnings


#: Requête normalisée -> SQL constant de confiance. Seule voie vers le moteur :
#: le texte saisi sert de clé de recherche et n'est jamais exécuté.
_APPROVED_DIAGNOSTICS: Final[Mapping[str, str]] = {
    "SELECT 1": "SELECT 1",
    "SELECT COUNT(*) FROM STUDENTS": "SELECT COUNT(*) FROM students",
    "SELECT COUNT(*) FROM ENROLLMENTS": "SELECT COUNT(*) FROM enrollments",
    "SELECT COUNT(*) FROM PAYMENTS": "SELECT COUNT(*) FROM payments",
}


def approved_diagnostic(sql: str) -> TextClause | None:
    """Le diagnostic approuvé correspondant à ce SQL, ou None.

    Correspondance exacte après normalisation des espaces et de la casse.
    Aucun identifiant ni littéral saisi n'est recopié dans la requête.
    """
    constant = _APPROVED_DIAGNOSTICS.get(" ".join(sql.strip().split()).upper())
    return None if constant is None else text(constant)


def _authorise(tenant_slug: str, sql: str, limit: int) -> TextClause:
    """Porte unique d'exécution : tout refus lève avant l'ouverture d'une connexion."""
    from app.core.slug import validate_tenant_slug

    validate_tenant_slug(tenant_slug)
    if tenant_slug in SYSTEM_DATABASES:
        raise PermissionDeniedError("System database is not a tenant")
    if not settings.DB_DIAGNOSTICS_ENABLED:
        raise PermissionDeniedError("DB diagnostics are disabled")
    statement = approved_diagnostic(sql)
    if statement is None:
        raise PermissionDeniedError("Only approved read-only diagnostics can be executed")
    if not 1 <= limit <= 10_000:
        raise ValueError("Invalid diagnostic row limit")
    return statement


async def execute_sql(
    tenant_slug: str,
    sql: str,
    *,
    limit: int,
    actor_id: int,
) -> dict[str, Any]:
    statement = _authorise(tenant_slug, sql, limit)
    logger.warning(
        "DB DIAGNOSTIC user_id=%s tenant=%s operation=%s",
        actor_id,
        log_safe(tenant_slug),
        statement.text,
    )
    start = time.perf_counter()
    async with short_lived_engine(tenant_database_url(tenant_slug), pool_pre_ping=True) as engine:
        async with engine.connect() as conn:
            try:
                result = await conn.execute(statement)
            except SQLAlchemyError as exc:
                raise RuntimeError("DB diagnostic failed") from exc

            elapsed_ms = (time.perf_counter() - start) * 1000
            fetched = result.fetchmany(limit + 1)
            truncated = len(fetched) > limit
            rows = fetched[:limit]
            columns = list(result.keys())
            return {
                "rowcount": len(rows),
                "columns": columns,
                "rows": [[_serialise(v) for v in row] for row in rows],
                "elapsed_ms": elapsed_ms,
                "truncated": truncated,
            }


def _serialise(value: Any) -> Any:
    """Convert non-JSON-friendly values (datetime, Decimal, bytes) to strings."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)
