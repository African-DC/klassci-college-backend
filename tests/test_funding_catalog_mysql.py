"""Le catalogue et son audit sur le MySQL migré de la CI."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.audit import AuditLog
from app.core.exceptions import BusinessValidationError, ConflictError
from app.models.funding import FundingCategory, FundingOrganization
from app.repositories import funding_repository as repo
from app.schemas.funding import CategoryCreate, OrganizationCreate
from app.services import funding_catalog as service

URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    os.environ.get("CI") != "true" and os.environ.get("RUN_MYSQL_TESTS") != "1",
    reason="base MySQL migrée requise",
)


async def test_catalogue_persistence_and_audit() -> None:
    assert URL.startswith("mysql+aiomysql://") and "{tenant}" not in URL
    engine = create_async_engine(URL)
    code = f"fund-{uuid4().hex}"
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                async with AsyncSession(
                    bind=connection,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                ) as db:
                    category = await service.create_category(
                        db, CategoryCreate(code=code, name="Collectivité"), actor=1
                    )
                    data = OrganizationCreate(
                        code=code, name="Mairie", category_id=category.id
                    )
                    org = await service.create_organization(db, data, actor=1)
                    org_id, category_id = org.id, category.id
                    rows, total = await repo.list_entries(
                        db,
                        FundingOrganization,
                        q=code,
                        active=True,
                        page=1,
                        size=25,
                        category_id=category_id,
                    )
                    assert total == 1 and [row.id for row in rows] == [org_id]
                    assert await repo.category_labels(db, {category_id}) == {
                        category_id: "Collectivité"
                    }
                    with pytest.raises(ConflictError):
                        await service.create_organization(db, data, actor=1)
                    await service.set_active(db, FundingOrganization, org_id, False, actor=1)
                    await service.set_active(db, FundingCategory, category_id, False, actor=1)
                    with pytest.raises(BusinessValidationError):
                        await service.set_active(db, FundingOrganization, org_id, True, actor=1)
                    await db.rollback()
                    archived = await repo.get_entry(db, FundingOrganization, org_id)
                    assert archived is not None and not archived.active
                    actions = await db.execute(
                        select(AuditLog.action).where(
                            AuditLog.entity_type == "funding_organizations",
                            AuditLog.entity_id == org_id,
                        )
                    )
                    assert len(list(actions.scalars())) == 2
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()
