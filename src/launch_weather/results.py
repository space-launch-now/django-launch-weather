"""Result records the service functions return."""

from __future__ import annotations

from dataclasses import dataclass, field

from .providers import OutOfCoverage, ProviderError, RateLimited


@dataclass
class RefreshResult:
    requests: int = 0
    written: int = 0
    skipped: int = 0  # specs with no row: beyond the horizon, or the provider lacked the hour
    errors: int = 0  # all failed requests; the three below are parts of it
    rate_limited: int = 0
    out_of_coverage: int = 0
    provider_errors: int = 0
    unresolved_pads: int = 0  # pads that no provider could serve this tick
    truncated: bool = False  # stopped early by max_requests

    def count_error(self, exc: ProviderError) -> None:
        self.errors += 1
        if isinstance(exc, RateLimited):
            self.rate_limited += 1
        elif isinstance(exc, OutOfCoverage):
            self.out_of_coverage += 1
        else:
            self.provider_errors += 1


@dataclass
class TickResult:
    refresh: RefreshResult = field(default_factory=RefreshResult)
    liftoff_written: int = 0
    liftoff_pending: int = 0  # no row yet; the next tick tries again
    liftoff_left_for_backfill: int = 0  # no row, more than 6 h after NET
    liftoff_errors: int = 0
    liftoff_requests: int = 0


@dataclass
class BackfillResult:
    requests: int = 0
    written: int = 0
    replaced: int = 0  # archive rows replaced under force
    skipped_existing: int = 0
    no_data: int = 0
    not_supported: int = 0
    errors: int = 0
