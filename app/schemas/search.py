"""Minimal search projections, not full administrative records."""

from typing import Literal

from pydantic import BaseModel, Field

SearchKind = Literal["student", "class", "teacher", "parent", "enrollment", "receipt", "event"]


class SearchResult(BaseModel):
    type: SearchKind
    id: int
    label: str
    subtitle: str | None = None


class SearchResponse(BaseModel):
    results: list[SearchResult]
    # Matching rows per returned kind, capped at 1000 (1000 means 1000 or more).
    totals: dict[SearchKind, int] = {}


class SearchRequest(BaseModel):
    q: str = Field(min_length=2, max_length=100)
    types: list[SearchKind] | None = Field(default=None, min_length=1, max_length=5)


class PreviewRequest(BaseModel):
    type: SearchKind
    id: int = Field(gt=0, le=9007199254740991)


class PreviewField(BaseModel):
    label: str
    value: str


class SearchPreview(BaseModel):
    type: SearchKind
    id: int
    label: str
    fields: list[PreviewField]


class SpotlightSuggestions(BaseModel):
    enrollment_review_count: int | None = Field(default=None, ge=0, le=9007199254740991)
    attendance_absent_count: int | None = Field(default=None, ge=0, le=9007199254740991)
    pending_evaluation_count: int | None = Field(default=None, ge=0, le=9007199254740991)
    unpaid_fee_line_count: int | None = Field(default=None, ge=0, le=9007199254740991)
