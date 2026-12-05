"""Opt-in phase durations on disposable test deployments only."""

from time import perf_counter

from fastapi import Response

from app.core.config import settings


class SpotlightTiming:
    def __init__(self, response: Response) -> None:
        self.response = response
        self.enabled = settings.APP_ENV == "test" and settings.SPOTLIGHT_TIMING_ENABLED
        self.started = self.previous = perf_counter() if self.enabled else 0.0
        self.phases: list[str] = []

    def mark(self, phase: str) -> None:
        if not self.enabled:
            return
        now = perf_counter()
        self.phases.append(f"{phase};dur={(now - self.previous) * 1000:.2f}")
        self.previous = now

    def finish(self) -> None:
        if not self.enabled:
            return
        self.phases.append(f"handler;dur={(perf_counter() - self.started) * 1000:.2f}")
        self.response.headers["Server-Timing"] = ", ".join(self.phases)
