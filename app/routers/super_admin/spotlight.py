"""Manage the Spotlight pilot from the authenticated platform tenant."""

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.core.audit import Actor, current_actor
from app.core.config import settings
from app.core.dependencies import TokenData, get_current_user, require_permission
from app.core.exceptions import PermissionDeniedError
from app.services.tenants.spotlight import read_pilot, write_pilot

router = APIRouter(prefix="/tenants", tags=["super-admin"])


class PilotState(BaseModel):
    remote_enabled: bool


class PilotChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_enabled: StrictBool
    remote_enabled: StrictBool
    reason: str = Field(min_length=5, max_length=300)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 5 or any(ord(char) < 32 for char in value):
            raise ValueError("Provide a meaningful single-line reason")
        return value


def platform_actor(user: TokenData) -> Actor:
    actor = current_actor.get()
    if (
        user.auth_method != "jwt"
        or user.tenant_id != settings.LOCAL_TENANT_ID
        or actor is None
        or actor.user_id != user.user_id
    ):
        raise PermissionDeniedError("Platform session required")
    return actor


@router.get("/{slug}/spotlight", response_model=PilotState)
async def get_pilot(
    slug: str,
    response: Response,
    current_user: TokenData = Depends(get_current_user),
    _: None = require_permission("super-admin:tenants:spotlight:write"),
) -> PilotState:
    platform_actor(current_user)
    response.headers["Cache-Control"] = "private, no-store"
    return PilotState(remote_enabled=await read_pilot(slug))


@router.patch("/{slug}/spotlight", response_model=PilotState)
async def change_pilot(
    slug: str,
    data: PilotChange,
    response: Response,
    current_user: TokenData = Depends(get_current_user),
    _: None = require_permission("super-admin:tenants:spotlight:write"),
) -> PilotState:
    actor = platform_actor(current_user)
    response.headers["Cache-Control"] = "private, no-store"
    enabled = await write_pilot(
        slug,
        expected=data.expected_enabled,
        enabled=data.remote_enabled,
        reason=data.reason,
        actor=actor,
        actor_tenant=current_user.tenant_id,
    )
    return PilotState(remote_enabled=enabled)
