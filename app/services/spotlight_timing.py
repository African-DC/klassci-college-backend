"""Opt-in phase durations on disposable test deployments only."""

from os import getpid
from time import perf_counter

from fastapi import Response

from app.core.config import settings


def timing_enabled() -> bool:
    return settings.APP_ENV == "test" and settings.SPOTLIGHT_TIMING_ENABLED


class SpotlightTiming:
    def __init__(
        self,
        response: Response,
        *,
        auth_ms: float | None = None,
        tenant_gate_ms: float | None = None,
        auth_checkout_ms: float | None = None,
        auth_identity_ms: float | None = None,
    ) -> None:
        self.response = response
        self.enabled = timing_enabled()
        self.started = self.previous = perf_counter() if self.enabled else 0.0
        self.phases: list[str] = []
        if self.enabled:
            for phase, duration in (
                ("auth", auth_ms),
                ("tenant_gate", tenant_gate_ms),
                ("auth_checkout", auth_checkout_ms),
                ("auth_identity", auth_identity_ms),
            ):
                if duration is not None:
                    self.phases.append(f"{phase};dur={duration:.2f}")

    def mark(self, phase: str) -> None:
        if not self.enabled:
            return
        now = perf_counter()
        self.phases.append(f"{phase};dur={(now - self.previous) * 1000:.2f}")
        self.previous = now

    def record(self, phase: str, duration_ms: float) -> None:
        """Record a nested phase without moving the outer phase boundary."""
        if self.enabled:
            self.phases.append(f"{phase};dur={duration_ms:.2f}")

    def finish(self) -> None:
        if not self.enabled:
            return
        self.phases.append(f"handler;dur={(perf_counter() - self.started) * 1000:.2f}")
        self.response.headers["Server-Timing"] = ", ".join(self.phases)
        # Disposable benchmark only: prove that both API processes serve traffic.
        self.response.headers["X-Spotlight-Worker"] = str(getpid())
