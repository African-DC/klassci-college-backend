"""Paramètres des financeurs : droits distincts pour chaque mutation."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import TokenData, get_current_user, get_tenant_db, require_permission
from app.models.funding import FundingCategory, FundingOrganization
from app.repositories import funding_repository as repo
from app.schemas.funding import (
    CategoryCreate,
    CategoryPage,
    CategoryResponse,
    CategoryUpdate,
    FundingStatusUpdate,
    OrganizationCreate,
    OrganizationPage,
    OrganizationResponse,
    OrganizationUpdate,
)
from app.services import funding_catalog as service

router = APIRouter(prefix="/admin/funding", tags=["admin", "funding"])


@router.get("/categories", response_model=CategoryPage)
async def list_categories(
    q: str = Query("", max_length=100),
    active: bool | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    _: None = require_permission("funding:read"),
    db: AsyncSession = Depends(get_tenant_db),
) -> CategoryPage:
    rows, total = await repo.list_entries(
        db, FundingCategory, q=q, active=active, page=page, size=size
    )
    return CategoryPage(
        items=[CategoryResponse.model_validate(row) for row in rows],
        total=total,
        page=page,
        size=size,
    )


@router.post("/categories", response_model=CategoryResponse, status_code=201)
async def create_category(
    data: CategoryCreate,
    user: TokenData = Depends(get_current_user),
    _: None = require_permission("funding:create"),
    db: AsyncSession = Depends(get_tenant_db),
) -> CategoryResponse:
    return CategoryResponse.model_validate(
        await service.create_category(db, data, actor=user.user_id)
    )


@router.put("/categories/{entry_id}", response_model=CategoryResponse)
async def update_category(
    entry_id: int,
    data: CategoryUpdate,
    user: TokenData = Depends(get_current_user),
    _: None = require_permission("funding:update"),
    db: AsyncSession = Depends(get_tenant_db),
) -> CategoryResponse:
    return CategoryResponse.model_validate(
        await service.update_category(db, entry_id, data, actor=user.user_id)
    )


@router.patch("/categories/{entry_id}/status", response_model=CategoryResponse)
async def set_category_status(
    entry_id: int,
    data: FundingStatusUpdate,
    user: TokenData = Depends(get_current_user),
    _: None = require_permission("funding:archive"),
    db: AsyncSession = Depends(get_tenant_db),
) -> CategoryResponse:
    return CategoryResponse.model_validate(
        await service.set_active(db, FundingCategory, entry_id, data.active, actor=user.user_id)
    )


@router.get("/organizations", response_model=OrganizationPage)
async def list_organizations(
    q: str = Query("", max_length=100),
    active: bool | None = None,
    category_id: int | None = Query(None, gt=0),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    _: None = require_permission("funding:read"),
    db: AsyncSession = Depends(get_tenant_db),
) -> OrganizationPage:
    rows, total = await repo.list_entries(
        db, FundingOrganization, q=q, active=active, page=page, size=size, category_id=category_id
    )
    labels = await repo.category_labels(db, {row.category_id for row in rows})
    return OrganizationPage(
        items=[
            OrganizationResponse.model_validate(row).model_copy(
                update={"category_name": labels.get(row.category_id)}
            )
            for row in rows
        ],
        total=total,
        page=page,
        size=size,
    )


@router.post("/organizations", response_model=OrganizationResponse, status_code=201)
async def create_organization(
    data: OrganizationCreate,
    user: TokenData = Depends(get_current_user),
    _: None = require_permission("funding:create"),
    db: AsyncSession = Depends(get_tenant_db),
) -> OrganizationResponse:
    return OrganizationResponse.model_validate(
        await service.create_organization(db, data, actor=user.user_id)
    )


@router.put("/organizations/{entry_id}", response_model=OrganizationResponse)
async def update_organization(
    entry_id: int,
    data: OrganizationUpdate,
    user: TokenData = Depends(get_current_user),
    _: None = require_permission("funding:update"),
    db: AsyncSession = Depends(get_tenant_db),
) -> OrganizationResponse:
    return OrganizationResponse.model_validate(
        await service.update_organization(db, entry_id, data, actor=user.user_id)
    )


@router.patch("/organizations/{entry_id}/status", response_model=OrganizationResponse)
async def set_organization_status(
    entry_id: int,
    data: FundingStatusUpdate,
    user: TokenData = Depends(get_current_user),
    _: None = require_permission("funding:archive"),
    db: AsyncSession = Depends(get_tenant_db),
) -> OrganizationResponse:
    return OrganizationResponse.model_validate(
        await service.set_active(db, FundingOrganization, entry_id, data.active, actor=user.user_id)
    )
