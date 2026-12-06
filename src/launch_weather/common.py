"""Constants and small helpers the service modules share."""

from __future__ import annotations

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


def values(source: Reading | LaunchWeather) -> dict:
    """The weather values of a reading or a stored row."""
    return {name: getattr(source, name) for name in VALUE_FIELDS}


def row_fields(reading: Reading, point: Point, fetched_at: datetime, provider: str) -> dict:
    return {
        **values(reading),
        "latitude": point.latitude,
        "longitude": point.longitude,
        "fetched_at": fetched_at,
        "provider": provider,
        "model_name": reading.model_name[:40],
    }


def fields_from_row(row: LaunchWeather) -> dict:
    """The row fields copied from a stored row, for writing a copy of it."""
    return {
        **values(row),
        "latitude": row.latitude,
        "longitude": row.longitude,
        "fetched_at": row.fetched_at,
        "provider": row.provider,
        "model_name": row.model_name,
    }
