"""Administrative search: each provider requires its own existing read permission."""

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_tenant_db, has_permission, require_any_permission
from app.repositories.search_repository import search_classes, search_students
from app.schemas.search import SearchRequest, SearchResponse, SearchResult

router = APIRouter(prefix="/admin/search", tags=["search"])


@router.post("", response_model=SearchResponse)
async def search(
    response: Response,
    data: SearchRequest,
    _: None = require_any_permission("admin:students:read", "admin:classes:read"),
    students_allowed: bool = has_permission("admin:students:read"),
    classes_allowed: bool = has_permission("admin:classes:read"),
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
    return SearchResponse(results=results)
