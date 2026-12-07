"""Sentry SDK initialization.

No-op si SENTRY_DSN n'est pas défini. Doit être appelé AVANT la création
de l'instance FastAPI() pour que les middlewares Sentry s'attachent
correctement.
"""

import logging
from typing import Any
from urllib.parse import urlsplit

from app.core.config import settings

logger = logging.getLogger(__name__)


def init_sentry() -> None:
    """Initialize Sentry if SENTRY_DSN is configured.

    Strips Authorization headers and cookies from events before sending.
    Safe to call when DSN is empty (early return, no SDK import).
    """
    if not settings.SENTRY_DSN:
        logger.info("Sentry disabled (no SENTRY_DSN configured)")
        return

    import sentry_sdk
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
    from sentry_sdk.integrations.starlette import StarletteIntegration

    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.SENTRY_ENVIRONMENT or settings.APP_ENV,
        release=settings.APP_VERSION,
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
        profiles_sample_rate=0.0,
        send_default_pii=False,
        integrations=[
            StarletteIntegration(transaction_style="endpoint"),
            FastApiIntegration(transaction_style="endpoint"),
            SqlalchemyIntegration(),
        ],
        before_send=_strip_sensitive_data,  # type: ignore[arg-type]
        before_send_transaction=_strip_sensitive_data,  # type: ignore[arg-type]
    )
    logger.info(
        "Sentry initialized (env=%s release=%s traces=%.2f)",
        settings.SENTRY_ENVIRONMENT or settings.APP_ENV,
        settings.APP_VERSION,
        settings.SENTRY_TRACES_SAMPLE_RATE,
    )


_REDACT_HEADERS: frozenset[str] = frozenset({"authorization", "cookie", "x-api-key"})


def _strip_sensitive_data(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any] | None:
    """Redact auth data; drop sensitive Spotlight errors and transactions."""
    request = event.get("request")
    if isinstance(request, dict):
        headers = request.get("headers")
        if isinstance(headers, dict):
            for key in list(headers):
                if key.lower() in _REDACT_HEADERS:
                    headers[key] = "[redacted]"
        request.pop("cookies", None)
    # Spotlight receives names and identifiers in JSON, not URLs. A request
    # body, exception locals, breadcrumbs or SQL spans could still carry them.
    # Other endpoints retain the existing diagnostic detail.
    url = request.get("url", "") if isinstance(request, dict) else ""
    try:
        path = urlsplit(url).path.rstrip("/") if isinstance(url, str) else ""
    except ValueError:
        path = ""
    if path.endswith(
        (
            "/admin/search",
            "/admin/search/preview",
            "/admin/search/suggestions",
            "/teacher/search",
            "/teacher/search/suggestions",
            "/parent/search",
            "/parent/search/receipt",
            "/parent/search/receipt/pdf",
            "/parent/search/suggestions",
            "/student/search",
            "/student/search/receipt",
            "/student/search/receipt/pdf",
            "/student/search/suggestions",
        )
    ):
        # Drop the event entirely: a partial scrub cannot guarantee that a
        # captured exception, SQL binding or custom tag contains no pupil name.
        # Request timing remains available through sanitized infrastructure
        # metrics; no Sentry error/transaction payload is sent for these routes.
        return None
    return event
