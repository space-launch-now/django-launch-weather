"""Open-Meteo backend. HTTP goes through an injected requests.Session."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import requests

from .. import conf
from .base import Credit, Point, ProviderError, RateLimited, Reading

FREE_FORECAST = "https://api.open-meteo.com/v1/forecast"
FREE_ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
CUSTOMER_FORECAST = "https://customer-api.open-meteo.com/v1/forecast"
CUSTOMER_ARCHIVE = "https://customer-archive-api.open-meteo.com/v1/archive"

# Hourly names from the docs page. `current` takes the same names (the docs say every
# hourly variable is available as current).
FORECAST_VARIABLES = (
    "temperature_2m",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
    "cloud_cover",
    "cloud_cover_low",
    "cloud_cover_mid",
    "cloud_cover_high",
    "precipitation_probability",
    "weather_code",
)
# The archive has no rain probability.
ARCHIVE_VARIABLES = tuple(v for v in FORECAST_VARIABLES if v != "precipitation_probability")

IFS_START = date(2017, 1, 1)


def _num(values: list | None, i: int) -> float | None:
    if not values or i >= len(values):
        return None
    return values[i]


def _code(value) -> int | None:
    return None if value is None else int(value)


def _parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


class OpenMeteoProvider:
    name = "open_meteo"
    credit = Credit(text="Weather: Open-Meteo", url="https://open-meteo.com/")

    def __init__(
        self,
        session: requests.Session | None = None,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
    ):
        self.session = session or requests.Session()
        self.api_key = conf.get("OPEN_METEO_API_KEY") if api_key is None else api_key
        self.base_url = conf.get("OPEN_METEO_BASE_URL") if base_url is None else base_url
        self.timeout = conf.get("REQUEST_TIMEOUT") if timeout is None else timeout

    # -- interface ---------------------------------------------------------

    def covers(self, point: Point) -> bool:
        return True

    def forecast(
        self, points: Sequence[Point], start: datetime, end: datetime
    ) -> dict[str, list[Reading]]:
        if not points:
            return {}
        params = self._location_params(points)
        params.update(
            hourly=",".join(FORECAST_VARIABLES),
            start_date=start.astimezone(UTC).date().isoformat(),
            end_date=end.astimezone(UTC).date().isoformat(),
        )
        blocks = self._get(self._endpoint("forecast"), params, len(points))
        result: dict[str, list[Reading]] = {}
        lo, hi = start.astimezone(UTC), end.astimezone(UTC)
        for point, block in zip(points, blocks, strict=True):
            readings = self._hourly_readings(block, "best_match")
            result[point.key] = [r for r in readings if lo <= r.valid_time <= hi]
        return result

    def current(self, points: Sequence[Point]) -> dict[str, Reading]:
        if not points:
            return {}
        params = self._location_params(points)
        params["current"] = ",".join(FORECAST_VARIABLES)
        blocks = self._get(self._endpoint("forecast"), params, len(points))
        result: dict[str, Reading] = {}
        for point, block in zip(points, blocks, strict=True):
            cur = block.get("current")
            if not cur or "time" not in cur:
                raise ProviderError("Reply has no current block")
            result[point.key] = self._reading(cur, "best_match")
        return result

    def archive(self, point: Point, start: date, end: date) -> list[Reading]:
        # IFS covers 2017 on, ERA5 before. `era5_seamless` returns every archive variable;
        # `era5_land` returns temperature only. A range that spans the line is split.
        readings: list[Reading] = []
        if start < IFS_START:
            era_end = min(end, date(2016, 12, 31))
            readings += self._archive_call(point, start, era_end, conf.get("ARCHIVE_ERA5_MODEL"))
        if end >= IFS_START:
            ifs_start = max(start, IFS_START)
            readings += self._archive_call(point, ifs_start, end, conf.get("ARCHIVE_IFS_MODEL"))
        return readings

    # -- internals ---------------------------------------------------------

    def _archive_call(self, point: Point, start: date, end: date, model: str) -> list[Reading]:
        params = self._location_params([point])
        params.update(
            hourly=",".join(ARCHIVE_VARIABLES),
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            models=model,
        )
        (block,) = self._get(self._endpoint("archive"), params, 1)
        return self._hourly_readings(block, model)

    def _endpoint(self, kind: str) -> str:
        if self.base_url:
            path = "v1/forecast" if kind == "forecast" else "v1/archive"
            return f"{self.base_url.rstrip('/')}/{path}"
        if self.api_key:
            return CUSTOMER_FORECAST if kind == "forecast" else CUSTOMER_ARCHIVE
        return FREE_FORECAST if kind == "forecast" else FREE_ARCHIVE

    def _location_params(self, points: Sequence[Point]) -> dict[str, Any]:
        params: dict[str, Any] = {
            "latitude": ",".join(repr(p.latitude) for p in points),
            "longitude": ",".join(repr(p.longitude) for p in points),
            "wind_speed_unit": "ms",
            "temperature_unit": "celsius",
            "timezone": "GMT",
        }
        if self.api_key:
            params["apikey"] = self.api_key
        return params

    def _get(self, url: str, params: dict[str, Any], expected: int) -> list[dict]:
        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
        except requests.RequestException as exc:
            raise ProviderError(f"Request failed: {exc}") from exc
        if response.status_code == 429:
            raise RateLimited("Rate limited", retry_after=_retry_after(response))
        if response.status_code != 200:
            reason = ""
            try:
                reason = str(response.json().get("reason", ""))
            except ValueError:
                pass
            raise ProviderError(f"HTTP {response.status_code} {reason}".strip())
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderError("Reply is not JSON") from exc
        blocks = data if isinstance(data, list) else [data]
        if len(blocks) != expected or not all(isinstance(b, dict) for b in blocks):
            raise ProviderError(f"Expected {expected} locations, got {len(blocks)}")
        return blocks

    def _hourly_readings(self, block: dict, model: str) -> list[Reading]:
        hourly = block.get("hourly")
        if not hourly or "time" not in hourly:
            raise ProviderError("Reply has no hourly block")
        out = []
        for i, t in enumerate(hourly["time"]):
            row = {"time": t} | {k: _num(v, i) for k, v in hourly.items() if k != "time"}
            out.append(self._reading(row, model))
        return out

    @staticmethod
    def _reading(row: dict, model: str) -> Reading:
        return Reading(
            valid_time=_parse_time(row["time"]),
            temperature_c=row.get("temperature_2m"),
            wind_speed_ms=row.get("wind_speed_10m"),
            wind_gust_ms=row.get("wind_gusts_10m"),
            wind_direction_deg=row.get("wind_direction_10m"),
            cloud_cover_pct=row.get("cloud_cover"),
            cloud_low_pct=row.get("cloud_cover_low"),
            cloud_mid_pct=row.get("cloud_cover_mid"),
            cloud_high_pct=row.get("cloud_cover_high"),
            precip_probability_pct=row.get("precipitation_probability"),
            weather_code=_code(row.get("weather_code")),
            model_name=model,
        )


def _retry_after(response: requests.Response) -> float | None:
    value = response.headers.get("Retry-After")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None
