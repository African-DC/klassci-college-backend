"""Supported API launcher: tie Uvicorn worker count to upload slot partition."""

import uvicorn

from app.core.config import settings


def main() -> None:
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, workers=settings.API_WORKERS)


if __name__ == "__main__":
    main()
