"""Base SQLite des versements et des prises en charge, pour les tests de service.

Les tests qui s'appuient dessus exécutent le vrai code des services. Seule la
session change : une session synchrone SQLite, présentée comme une
`AsyncSession` par `AsyncBridge`. Les tables sont celles des modèles de
l'application, copiées dans un `MetaData` à part, avec l'identifiant en
`Integer` pour que SQLite l'auto-incrémente.

Les effets de bord qui sortent de la base (journal d'audit, notifications,
rendu des réponses) restent à patcher dans chaque test : ce ne sont pas des
règles de versement.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, Integer, MetaData, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import Cast

from app.core.database import Base
from app.models.academic import SchoolSettings
from app.models.cash_session import CashSession
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.fee import (
    EnrollmentFee,
    EnrollmentFeeStatus,
    FeeCategory,
    FeeVariant,
    Payment,
    PaymentAllocation,
)
from app.models.funding import FundingCategory, FundingOrganization
from app.models.permission import Permission, Role, RolePermission, UserRole

ANNEE = 2026
INSCRIPTION = 500

TABLES = (
    "school_settings",
    "users",
    "students",
    "enrollments",
    "fee_categories",
    "fee_variants",
    "enrollment_fees",
    "payments",
    "payment_allocations",
    "levels",
    "classes",
    "academic_years",
    "cash_sessions",
    "funding_categories",
    "funding_organizations",
    "roles",
    "permissions",
    "role_permissions",
    "user_roles",
)


class AsyncBridge:
    """Une session synchrone déguisée en `AsyncSession`, pour les services."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def execute(self, statement: object) -> Any:
        return self.session.execute(statement)  # type: ignore[arg-type]

    def add(self, instance: object) -> None:
        self.session.add(instance)

    async def flush(self) -> None:
        self.session.flush()

    async def delete(self, instance: object) -> None:
        self.session.delete(instance)

    async def commit(self) -> None:
        self.session.flush()

    def begin_nested(self) -> _Sans:
        return _Sans()


class _Sans:
    """Transaction imbriquée sans effet : l'essai reste dans la session de test."""

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> bool:
        return False


@compiles(Cast, "sqlite")
def _cast_date_pour_sqlite(element: Cast, compiler: Any, **kw: Any) -> str:
    """`CAST(x AS DATE)` rend un nombre sous SQLite, pas une date : on rend `date(x)`.

    Seul le transtypage en date est réécrit. MySQL, en production, garde sa forme.
    """
    if isinstance(element.type, Date):
        return f"date({compiler.process(element.clause, **kw)})"
    return compiler.visit_cast(element, **kw)


def _schema() -> list[Any]:
    miroir = MetaData()
    for table in Base.metadata.tables.values():
        table.to_metadata(miroir)
    tables = []
    for nom in TABLES:
        table = miroir.tables[nom]
        if "id" in table.c:
            table.c.id.type = Integer()
        tables.append(table)
    return tables


@contextmanager
def base_funding() -> Iterator[tuple[AsyncBridge, Session]]:
    """Une base neuve, vide, et le pont qui la sert au service."""
    engine = create_engine("sqlite://")
    for table in _schema():
        table.create(engine)
    with Session(engine) as session:
        yield AsyncBridge(session), session
    engine.dispose()


def ajouter_reglages(
    session: Session,
    *,
    validation: bool = True,
    auto_validation: bool = False,
    activé: bool = True,
) -> None:
    session.add(
        SchoolSettings(
            id=1,
            school_name="Collège test",
            funding_enabled=activé,
            funding_validation_required=validation,
            funding_allow_self_validation=auto_validation,
        )
    )
    session.flush()


def ajouter_droits(session: Session, utilisateurs: dict[int, set[str]]) -> None:
    """Un rôle par utilisateur, portant exactement les droits demandés."""
    slugs = {slug for droits in utilisateurs.values() for slug in droits}
    permissions = {slug: Permission(slug=slug, name=slug) for slug in slugs}
    session.add_all(permissions.values())
    session.flush()
    for user_id, droits in utilisateurs.items():
        role = Role(name=f"role-{user_id}")
        session.add(role)
        session.flush()
        session.add_all(
            RolePermission(role_id=role.id, permission_id=permissions[slug].id) for slug in droits
        )
        session.add(UserRole(user_id=user_id, role_id=role.id))
    session.flush()


def ajouter_inscription(session: Session, *, categories: dict[int, tuple[str, Decimal]]) -> None:
    """Une inscription validée, un frais par catégorie : `{frais_id: (nom, montant)}`.

    La catégorie et la variante portent l'identifiant du frais : les tests
    retrouvent ainsi la catégorie d'une imputation sans table supplémentaire.
    """
    session.add(
        Enrollment(
            id=INSCRIPTION,
            student_id=1,
            class_id=1,
            academic_year_id=ANNEE,
            status=EnrollmentStatus.VALIDE,
        )
    )
    session.flush()
    for frais_id, (nom, montant) in categories.items():
        session.add(FeeCategory(id=frais_id, name=nom, is_mandatory=True))
        session.add(
            FeeVariant(
                id=frais_id,
                fee_category_id=frais_id,
                academic_year_id=ANNEE,
                amount=montant,
            )
        )
    session.flush()
    for frais_id, (_nom, montant) in categories.items():
        session.add(
            EnrollmentFee(
                id=frais_id,
                enrollment_id=INSCRIPTION,
                fee_variant_id=frais_id,
                fee_category_id=frais_id,
                amount=montant,
                status=EnrollmentFeeStatus.PENDING,
            )
        )
    session.flush()


def versement(
    session: Session,
    *,
    pid: int,
    montant: str,
    statut: str,
    methode: str = "cash",
    par: int,
    quand: datetime,
    imputations: dict[int, str] | None = None,
    enrollment_id: int | None = INSCRIPTION,
    **funding: Any,
) -> Payment:
    """Un versement et ses imputations `{frais_id: montant}`, écrits tels quels."""
    payment = Payment(
        id=pid,
        enrollment_id=enrollment_id,
        amount=Decimal(montant),
        method=methode,
        status=statut,
        received_by=par,
        created_at=quand,
        updated_at=quand,
        **funding,
    )
    session.add(payment)
    session.flush()
    for frais_id, part in (imputations or {}).items():
        session.add(
            PaymentAllocation(
                payment_id=pid,
                enrollment_fee_id=frais_id,
                amount=Decimal(part),
            )
        )
    session.flush()
    return payment


def jour(day: date, heure: int = 10) -> datetime:
    return datetime(day.year, day.month, day.day, heure, 0, 0)


# Ces trois modèles enregistrent leurs tables dans `Base.metadata` : ils doivent
# être importés avant `_schema()`, même si ce module ne s'en sert pas directement.
_TABLES_ENREGISTREES = (CashSession, FundingCategory, FundingOrganization)
