"""Réglages institutionnels, séparés de l'encaissement."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import TokenData, get_current_user, get_tenant_db, require_permission
from app.schemas.funding_policy import FundingPolicy
from app.services import funding_policy as service

router = APIRouter(prefix="/admin/funding/policy", tags=["admin", "funding"])


@router.get("", response_model=FundingPolicy)
async def get_funding_policy(
    _: None = require_permission("funding:policy:read"),
    db: AsyncSession = Depends(get_tenant_db),
) -> FundingPolicy:
    return await service.get_settings(db)


@router.put("", response_model=FundingPolicy)
async def update_funding_policy(
    data: FundingPolicy,
    actor: TokenData = Depends(get_current_user),
    _: None = require_permission("funding:policy:update"),
    db: AsyncSession = Depends(get_tenant_db),
) -> FundingPolicy:
    return await service.update_settings(db, data, actor=actor)
