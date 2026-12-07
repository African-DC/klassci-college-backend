"""SQL preview and allowlisted read-only platform diagnostics."""

from fastapi import APIRouter, Depends, HTTPException

from app.core.config import settings
from app.core.dependencies import TokenData, get_current_user, require_permission
from app.core.exceptions import PermissionDeniedError
from app.schemas.db_query import DBQueryRequest, DBQueryResponse, DBQueryWarning
from app.services.db_query_service import analyse_sql, approved_diagnostic, execute_sql

router = APIRouter(prefix="/db", tags=["super-admin"])


@router.post(
    "/query",
    response_model=DBQueryResponse,
    summary="Preview SQL or run an approved read-only tenant diagnostic",
)
async def run_query(
    data: DBQueryRequest,
    current_user: TokenData = Depends(get_current_user),
    _: None = require_permission("super-admin:db:execute"),
) -> DBQueryResponse:
    if current_user.tenant_id != settings.LOCAL_TENANT_ID:
        raise PermissionDeniedError("Platform session required")
    warnings = [DBQueryWarning(**w) for w in analyse_sql(data.sql)]

    if data.dry_run:
        if approved_diagnostic(data.sql) is None:
            warnings.append(
                DBQueryWarning(
                    code="PREVIEW_ONLY",
                    message="This SQL can be previewed but cannot be executed through the API.",
                    severity="warning",
                )
            )
        return DBQueryResponse(
            tenant_slug=data.tenant_slug,
            dry_run=True,
            warnings=warnings,
        )

    try:
        outcome = await execute_sql(
            data.tenant_slug,
            data.sql,
            limit=data.limit,
            actor_id=current_user.user_id,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return DBQueryResponse(
        tenant_slug=data.tenant_slug,
        dry_run=False,
        warnings=warnings,
        rowcount=outcome["rowcount"],
        columns=outcome["columns"],
        rows=outcome["rows"],
        elapsed_ms=outcome["elapsed_ms"],
        truncated=outcome["truncated"],
    )
