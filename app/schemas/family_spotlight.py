"""Minimal role-specific search projections, never document contents."""

from typing import Literal

from pydantic import BaseModel, Field


class FamilySearchRequest(BaseModel):
    q: str = Field(min_length=2, max_length=100)


class FamilySearchResult(BaseModel):
    type: Literal[
        "child",
        "evaluation",
        "bulletin",
        "child_bulletin",
        "certificate",
        "attendance_certificate",
        "receipt",
    ]
    id: int = Field(gt=0, le=9007199254740991)
    label: str
    subtitle: str | None = None
    child_id: int | None = Field(default=None, gt=0, le=9007199254740991)


class FamilySearchResponse(BaseModel):
    results: list[FamilySearchResult]


class FamilySuggestionsResponse(BaseModel):
    published_bulletin_count: int | None = Field(default=None, ge=0)
    today_absence_count: int | None = Field(default=None, ge=0)
    today_course_count: int | None = Field(default=None, ge=0)
    upcoming_evaluation_count: int | None = Field(default=None, ge=0)


class FamilyReceiptRequest(BaseModel):
    id: int = Field(gt=0, le=9007199254740991)
