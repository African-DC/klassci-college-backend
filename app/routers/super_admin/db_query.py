"""SQL preview and allowlisted read-only platform diagnostics."""

import logging

from fastapi import APIRouter, Depends, HTTPException

from app.core.config import settings
from app.core.dependencies import TokenData, get_current_user, require_permission
from app.core.exceptions import PermissionDeniedError
from app.schemas.db_query import DBQueryRequest, DBQueryResponse, DBQueryWarning
from app.services.db_query_service import analyse_sql, diagnostic_statement, execute_sql

router = APIRouter(prefix="/db", tags=["super-admin"])
logger = logging.getLogger("klassci.audit")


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
    if not data.dry_run and not settings.DB_DIAGNOSTICS_ENABLED:
        raise PermissionDeniedError("DB diagnostics are disabled")
    warnings_data = analyse_sql(data.sql)
    warnings = [DBQueryWarning(**w) for w in warnings_data]

    if data.dry_run:
        try:
            diagnostic_statement(data.sql)
        except PermissionDeniedError:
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

    statement = diagnostic_statement(data.sql)
    logger.warning(
        "DB DIAGNOSTIC user_id=%s tenant=%s operation=%s",
        current_user.user_id,
        data.tenant_slug,
        str(statement),
    )
    try:
        outcome = await execute_sql(data.tenant_slug, data.sql, limit=data.limit)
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
