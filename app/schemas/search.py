"""Minimal search projections, not full administrative records."""

from typing import Literal

from pydantic import BaseModel, Field


class SearchResult(BaseModel):
    type: Literal["student", "class", "teacher", "parent", "enrollment"]
    id: int
    label: str
    subtitle: str | None = None


class SearchResponse(BaseModel):
    results: list[SearchResult]


class SearchRequest(BaseModel):
    q: str = Field(min_length=2, max_length=100)
