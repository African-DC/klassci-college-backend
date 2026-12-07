"""Accès au catalogue via la session déjà isolée par établissement."""

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.fee import Payment
from app.models.funding import FundingCategory, FundingOrganization

CatalogEntry = FundingCategory | FundingOrganization


async def get_entry[T: (FundingCategory, FundingOrganization)](
    db: AsyncSession, model: type[T], entry_id: int, *, lock: bool = False
) -> T | None:
    stmt = select(model).where(model.id == entry_id)
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def list_entries[T: (FundingCategory, FundingOrganization)](
    db: AsyncSession,
    model: type[T],
    *,
    q: str,
    active: bool | None,
    page: int,
    size: int,
    category_id: int | None = None,
) -> tuple[list[T], int]:
    stmt = select(model)
    if q:
        stmt = stmt.where(
            or_(model.name.contains(q, autoescape=True), model.code.contains(q, autoescape=True))
        )
    if active is not None:
        stmt = stmt.where(model.active == active)
    if model is FundingOrganization and category_id is not None:
        stmt = stmt.where(FundingOrganization.category_id == category_id)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = await db.execute(
        stmt.order_by(model.name, model.id).offset((page - 1) * size).limit(size)
    )
    return list(rows.scalars()), total


async def category_labels(db: AsyncSession, ids: set[int]) -> dict[int, str]:
    """Une requête groupée, même pour une page entière d'organismes."""
    if not ids:
        return {}
    rows = await db.execute(
        select(FundingCategory.id, FundingCategory.name).where(FundingCategory.id.in_(ids))
    )
    return dict(rows.tuples().all())


async def list_available(
    db: AsyncSession, *, q: str, page: int, size: int
) -> tuple[list[tuple[int, str, str]], int]:
    """Le guichet ne reçoit ni coordonnées ni notes privées du catalogue."""
    stmt = (
        select(FundingOrganization.id, FundingOrganization.name, FundingCategory.name)
        .join(FundingCategory, FundingCategory.id == FundingOrganization.category_id)
        .where(FundingOrganization.active.is_(True), FundingCategory.active.is_(True))
    )
    if q:
        stmt = stmt.where(
            or_(
                FundingOrganization.name.contains(q, autoescape=True),
                FundingOrganization.code.contains(q, autoescape=True),
            )
        )
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = await db.execute(
        stmt.order_by(FundingOrganization.name, FundingOrganization.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return list(rows.tuples().all()), total


async def list_journal_organizations(
    db: AsyncSession, *, q: str, page: int, size: int, received_by: int | None
) -> tuple[list[tuple[int, str, str]], int]:
    """Options historiques, y compris archivées, limitées à la caisse lisible."""
    visible = select(Payment.id).where(
        Payment.method == "institutional_funding",
        Payment.funding_organization_id == FundingOrganization.id,
    )
    if received_by is not None:
        visible = visible.where(Payment.received_by == received_by)
    stmt = (
        select(FundingOrganization.id, FundingOrganization.name, FundingCategory.name)
        .join(FundingCategory, FundingCategory.id == FundingOrganization.category_id)
        .where(visible.exists())
    )
    if q:
        stmt = stmt.where(
            or_(
                FundingOrganization.name.contains(q, autoescape=True),
                FundingOrganization.code.contains(q, autoescape=True),
            )
        )
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = await db.execute(
        stmt.order_by(FundingOrganization.name, FundingOrganization.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return list(rows.tuples().all()), total
