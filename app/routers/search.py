"""Administrative search: each provider requires its own existing read permission."""

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_tenant_db, has_permission, require_any_permission
from app.repositories.search_repository import (
    search_classes,
    search_enrollments,
    search_parents,
    search_students,
    search_teachers,
)
from app.schemas.search import SearchRequest, SearchResponse, SearchResult

router = APIRouter(prefix="/admin/search", tags=["search"])


@router.post("", response_model=SearchResponse)
async def search(
    response: Response,
    data: SearchRequest,
    _: None = require_any_permission(
        "admin:students:read",
        "admin:classes:read",
        "admin:teachers:read",
        "admin:parents:read",
        "enrollments:read",
    ),
    students_allowed: bool = has_permission("admin:students:read"),
    classes_allowed: bool = has_permission("admin:classes:read"),
    teachers_allowed: bool = has_permission("admin:teachers:read"),
    parents_allowed: bool = has_permission("admin:parents:read"),
    enrollments_allowed: bool = has_permission("enrollments:read"),
    db: AsyncSession = Depends(get_tenant_db),
) -> SearchResponse:
    """Read-only search; a JSON body keeps pupil names out of URL access logs."""
    response.headers["Cache-Control"] = "private, no-store"
    query = " ".join(data.q.split())
    if len(query) < 2 or not any(char.isalnum() for char in query):
        return SearchResponse(results=[])

    # AsyncSession is not safe to share between concurrently running tasks.
    results: list[SearchResult] = []
    if students_allowed:
        results.extend(await search_students(db, query))
    if classes_allowed:
        results.extend(await search_classes(db, query))
    if teachers_allowed:
        results.extend(await search_teachers(db, query))
    if parents_allowed:
        results.extend(await search_parents(db, query))
    if enrollments_allowed:
        results.extend(await search_enrollments(db, query))
    return SearchResponse(results=results)
