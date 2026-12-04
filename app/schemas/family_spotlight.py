"""Minimal role-specific search projections, never document contents."""

from typing import Literal

from pydantic import BaseModel, Field


class FamilySearchRequest(BaseModel):
    q: str = Field(min_length=2, max_length=100)


class FamilySearchResult(BaseModel):
    type: Literal["child", "evaluation", "bulletin"]
    id: int = Field(gt=0, le=9007199254740991)
    label: str
    subtitle: str | None = None


class FamilySearchResponse(BaseModel):
    results: list[FamilySearchResult]
