"""Mutations du catalogue avec audit, sans écrire de paiement."""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, audit_log
from app.core.exceptions import BusinessValidationError, ConflictError, NotFoundError
from app.models.funding import FundingCategory, FundingOrganization
from app.repositories import funding_repository as repo
from app.schemas.funding import (
    CategoryCreate,
    CategoryUpdate,
    OrganizationCreate,
    OrganizationUpdate,
)


async def _entry[T: (FundingCategory, FundingOrganization)](
    db: AsyncSession, model: type[T], entry_id: int
) -> T:
    row = await repo.get_entry(db, model, entry_id, lock=True)
    if row is None:
        raise NotFoundError(model.__name__, entry_id)
    return row


async def _check_category(db: AsyncSession, category_id: int) -> None:
    category = await _entry(db, FundingCategory, category_id)
    if not category.active:
        raise BusinessValidationError("Cette catégorie de financeur est archivée.")


def _snapshot(row: repo.CatalogEntry) -> dict:
    keys = ["code", "name", "active"]
    if isinstance(row, FundingOrganization):
        keys += ["category_id", "phone", "email", "address", "contact_name", "notes"]
    return {key: getattr(row, key) for key in keys}


async def _save(
    db: AsyncSession, row: repo.CatalogEntry, *, actor: int, before: dict | None
) -> None:
    try:
        await db.flush()
        await db.refresh(row)
        await audit_log(
            db,
            entity_type=row.__tablename__,
            entity_id=row.id,
            user_id=actor,
            action=AuditAction.CREATE if before is None else AuditAction.UPDATE,
            old_values=before,
            new_values=_snapshot(row),
            subject_label=row.name,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("Ce code existe déjà dans le catalogue.") from exc


async def create_category(db: AsyncSession, data: CategoryCreate, *, actor: int) -> FundingCategory:
    row = FundingCategory(**data.model_dump(), active=True)
    db.add(row)
    await _save(db, row, actor=actor, before=None)
    return row


async def update_category(
    db: AsyncSession, entry_id: int, data: CategoryUpdate, *, actor: int
) -> FundingCategory:
    row = await _entry(db, FundingCategory, entry_id)
    before = _snapshot(row)
    row.name = data.name
    await _save(db, row, actor=actor, before=before)
    return row


async def create_organization(
    db: AsyncSession, data: OrganizationCreate, *, actor: int
) -> FundingOrganization:
    await _check_category(db, data.category_id)
    row = FundingOrganization(**data.model_dump(), active=True)
    db.add(row)
    await _save(db, row, actor=actor, before=None)
    return row


async def update_organization(
    db: AsyncSession, entry_id: int, data: OrganizationUpdate, *, actor: int
) -> FundingOrganization:
    row = await _entry(db, FundingOrganization, entry_id)
    if data.category_id != row.category_id:
        await _check_category(db, data.category_id)
    before = _snapshot(row)
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    await _save(db, row, actor=actor, before=before)
    return row


async def set_active[T: (FundingCategory, FundingOrganization)](
    db: AsyncSession, model: type[T], entry_id: int, active: bool, *, actor: int
) -> T:
    row = await _entry(db, model, entry_id)
    if active and isinstance(row, FundingOrganization):
        await _check_category(db, row.category_id)
    before = _snapshot(row)
    row.active = active
    await _save(db, row, actor=actor, before=before)
    return row
