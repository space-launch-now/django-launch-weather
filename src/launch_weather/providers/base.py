"""Provider interface: data types, errors and the Protocol."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol


class ProviderError(Exception):
    """Any provider failure."""


class RateLimited(ProviderError):
    def __init__(self, message: str = "Rate limited", retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class OutOfCoverage(ProviderError):
    """The provider has no data for this point."""


class NotSupported(ProviderError):
    """The provider lacks this call (for example no archive)."""


@dataclass(frozen=True)
class Credit:
    text: str
    url: str


@dataclass(frozen=True)
class Point:
    key: str
    latitude: float
    longitude: float


@dataclass(frozen=True)
class Reading:
    """One hour, SI units. Any value may be None."""

    valid_time: datetime
    temperature_c: float | None
    wind_speed_ms: float | None
    wind_gust_ms: float | None
    wind_direction_deg: float | None
    cloud_cover_pct: float | None
    cloud_low_pct: float | None
    cloud_mid_pct: float | None
    cloud_high_pct: float | None
    precip_probability_pct: float | None
    weather_code: int | None
    model_name: str


class WeatherProvider(Protocol):
    name: str
    credit: Credit

    def covers(self, point: Point) -> bool: ...

    def forecast(
        self, points: Sequence[Point], start: datetime, end: datetime
    ) -> dict[str, list[Reading]]: ...

    def current(self, points: Sequence[Point]) -> dict[str, Reading]: ...

    def archive(self, point: Point, start: date, end: date) -> list[Reading]: ...
