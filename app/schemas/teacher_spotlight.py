"""Minimal projections for the teacher's own Spotlight."""

from typing import Literal

from pydantic import BaseModel, Field


class TeacherSearchRequest(BaseModel):
    q: str = Field(min_length=2, max_length=100)


class TeacherSearchResult(BaseModel):
    type: Literal["class", "evaluation", "student", "course"]
    id: int = Field(gt=0, le=9007199254740991)
    label: str
    subtitle: str | None = None
    class_id: int | None = Field(default=None, gt=0, le=9007199254740991)


class TeacherSearchResponse(BaseModel):
    results: list[TeacherSearchResult]
