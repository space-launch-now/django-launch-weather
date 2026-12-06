"""Constants and small helpers the service modules share."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta

from .models import LaunchWeather
from .providers import Point, Reading

NOW_NEAR_NET = timedelta(minutes=60)  # a `now` row this close to NET becomes the liftoff row
LEFT_LIST_BACKFILL = timedelta(hours=6)
HOURLY_MAX_POINTS = 36
VALUE_FIELDS = (
    "temperature_c",
    "wind_speed_ms",
    "wind_gust_ms",
    "wind_direction_deg",
    "cloud_cover_pct",
    "cloud_low_pct",
    "cloud_mid_pct",
    "cloud_high_pct",
    "precip_probability_pct",
    "weather_code",
)
State = LaunchWeather.State
Source = LaunchWeather.Source


def _chunks(items: Sequence, size: int):
    for i in range(0, len(items), max(size, 1)):
        yield items[i : i + size]


def _values(reading: Reading) -> dict:
    return {name: getattr(reading, name) for name in VALUE_FIELDS}


def _row_fields(reading: Reading, point: Point, fetched_at: datetime, provider: str) -> dict:
    return {
        **_values(reading),
        "latitude": point.latitude,
        "longitude": point.longitude,
        "fetched_at": fetched_at,
        "provider": provider,
        "model_name": reading.model_name[:40],
    }


def _existing(keys: Iterable[str], states: Sequence[str]) -> dict[tuple[str, str], LaunchWeather]:
    rows = {}
    for chunk in _chunks(sorted(set(keys)), 500):
        for row in LaunchWeather.objects.filter(launch_key__in=chunk, state__in=states):
            rows[(row.launch_key, row.state)] = row
    return rows


def _existing_one(key: str, state: str) -> LaunchWeather | None:
    return _existing([key], [state]).get((key, state))
