"""Minimal search projections, not full administrative records."""

from typing import Literal

from pydantic import BaseModel


class SearchResult(BaseModel):
    type: Literal["student", "class"]
    id: int
    label: str
    subtitle: str | None = None


class SearchResponse(BaseModel):
    results: list[SearchResult]
