"""A scripted provider and spec helpers for the service tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from launch_weather.providers import Credit, NotSupported, Point, Reading
from launch_weather.spec import LaunchSpec

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def reading(when: datetime, model: str = "fake_model") -> Reading:
    return Reading(
        valid_time=when,
        temperature_c=float(when.hour),
        wind_speed_ms=4.0,
        wind_gust_ms=7.0,
        wind_direction_deg=90,
        cloud_cover_pct=50,
        cloud_low_pct=10,
        cloud_mid_pct=20,
        cloud_high_pct=30,
        precip_probability_pct=5,
        weather_code=2,
        model_name=model,
    )


class FakeProvider:
    """Serves one reading per hour. Queue exceptions in `errors`; each call pops one."""

    credit = Credit("Fake", "https://example.test/")

    def __init__(self, name="fake", *, errors=None, archive=True, lacks_hours=False, covers=True):
        self.name = name
        self.errors = list(errors or [])
        self.has_archive = archive
        self.lacks_hours = lacks_hours
        self._covers = covers
        self.calls: list[tuple] = []

    def covers(self, point):
        return self._covers

    def _maybe_fail(self):
        if self.errors:
            exc = self.errors.pop(0)
            if exc is not None:
                raise exc

    def forecast(self, points, start, end):
        self.calls.append(("forecast", [p.key for p in points], start, end))
        self._maybe_fail()
        if self.lacks_hours:
            return {p.key: [] for p in points}
        hours = _hours(start, end)
        return {p.key: [reading(h) for h in hours] for p in points}

    def current(self, points):
        self.calls.append(("current", [p.key for p in points]))
        self._maybe_fail()
        return {p.key: reading(NOW.replace(minute=15)) for p in points}

    def archive(self, point, start, end):
        self.calls.append(("archive", point.key, start, end))
        if not self.has_archive:
            raise NotSupported("no archive")
        self._maybe_fail()
        first = datetime(start.year, start.month, start.day, tzinfo=UTC)
        last = datetime(end.year, end.month, end.day, 23, tzinfo=UTC)
        return [reading(h, "archive_model") for h in _hours(first, last)]

    def kinds(self):
        return [c[0] for c in self.calls]


def _hours(start, end):
    first = start.replace(minute=0, second=0, microsecond=0)
    out = []
    while first <= end:
        out.append(first)
        first += timedelta(hours=1)
    return out


def make_spec(key="L1", pad="pad-1", net=None, phase="upcoming", lat=28.5, lon=-80.5, window=1):
    net = net or NOW + timedelta(hours=5, minutes=10)
    return LaunchSpec(
        key=key,
        point=Point(pad, lat, lon),
        net=net,
        window_start=net,
        window_end=net + timedelta(hours=window),
        phase=phase,
    )


def launch(
    *,
    id="3f9c1b2e-0000-0000-0000-000000000001",
    status=1,
    net=None,
    window_start=None,
    window_end=None,
    pad_id=7,
    pad_lat=28.5,
    pad_lon=-80.5,
    loc_lat=28.4,
    loc_lon=-80.6,
    tz="America/New_York",
    status_as="id",
):
    """A plain object shaped like a Launch Library launch."""
    net = net or NOW + timedelta(hours=5)
    location = SimpleNamespace(latitude=loc_lat, longitude=loc_lon, timezone_name=tz)
    pad = SimpleNamespace(id=pad_id, latitude=pad_lat, longitude=pad_lon, location=location)
    obj = SimpleNamespace(
        id=id,
        net=net,
        window_start=window_start or net,
        window_end=window_end or net + timedelta(hours=1),
        pad=pad,
    )
    if status_as == "id":
        obj.status_id = status
    else:
        obj.status = SimpleNamespace(id=status)
    return obj
