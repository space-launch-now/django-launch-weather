"""LaunchSpec and the helper that builds one from a host's launch object.

This module imports no Django model and no host code. It reads plain attributes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal

from . import conf
from .providers.base import Point

Phase = Literal["upcoming", "in_progress", "past"]

# Launch Library status ids (Terminus copies them, so one mapping serves both hosts).
PAST_STATUS_IDS = frozenset({3, 4, 7, 9, 6})  # Success, Failure, Partial, Deployed, In Flight
OPEN_STATUS_IDS = frozenset({1, 2, 5, 8})  # Go, TBD, Hold, TBC
IN_PROGRESS_GRACE = timedelta(hours=6)  # after window_end


@dataclass(frozen=True)
class LaunchSpec:
    key: str  # launch_key
    point: Point  # the pad, or the location when the pad has no coordinates
    net: datetime
    window_start: datetime
    window_end: datetime
    phase: Phase


def nearest_hour(moment: datetime) -> datetime:
    """The UTC hour nearest to `moment`, half rounded up."""
    moment = moment.astimezone(UTC)
    return moment.replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1 if moment.minute >= 30 else 0
    )


def horizon_end(now: datetime) -> datetime:
    """Last hour the provider can forecast: the end of day HORIZON_DAYS - 1 after today (UTC)."""
    last = now.astimezone(UTC).date() + timedelta(days=conf.get("HORIZON_DAYS") - 1)
    return datetime.combine(last, time(23), tzinfo=UTC)


def within_horizon(net: datetime, now: datetime) -> bool:
    return nearest_hour(net) <= horizon_end(now)


def status_id(launch: Any) -> int | None:
    """The status id, from `launch.status_id` or else `launch.status.id`."""
    value = getattr(launch, "status_id", None)
    if value is None:
        value = getattr(getattr(launch, "status", None), "id", None)
    return None if value is None else int(value)


def default_phase(launch: Any, now: datetime) -> Phase | None:
    """The default status mapping (plan section 8).

    - past: status 3, 4, 7, 9 or 6 (6 = In Flight: the rocket has left the pad).
    - in_progress: open status (1, 2, 5, 8) and now >= window_start, until 6 h after window_end.
    - upcoming: open status, now < window_start, and net inside the forecast horizon.

    Returns None (no weather, no row) for anything else: an unknown or missing status, an open
    launch more than 6 h past its window (stale data; a freeze could record a scrubbed launch),
    or an upcoming launch beyond the horizon.
    """
    sid = status_id(launch)
    if sid is None:
        return None
    if sid in PAST_STATUS_IDS:
        return "past"
    if sid not in OPEN_STATUS_IDS:
        return None
    start = launch.window_start or launch.net
    end = launch.window_end or launch.net
    if now >= start:
        return "in_progress" if now <= end + IN_PROGRESS_GRACE else None
    return "upcoming" if within_horizon(launch.net, now) else None


def spec_from_launch(launch: Any, now: datetime, *, phase_of=default_phase) -> LaunchSpec | None:
    """Build a LaunchSpec from any object with the Launch Library fields.

    Returns None, so the launch gets no weather, when: the location has no timezone_name,
    neither pad nor location has coordinates, `net` is missing, or `phase_of` returns None.
    """
    pad = getattr(launch, "pad", None)
    location = getattr(pad, "location", None)
    if pad is None or location is None or not getattr(location, "timezone_name", None):
        return None
    if getattr(launch, "net", None) is None:
        return None

    point = None
    for source in (pad, location):
        lat, lon = getattr(source, "latitude", None), getattr(source, "longitude", None)
        if lat is not None and lon is not None:
            point = Point(key=str(pad.id), latitude=float(lat), longitude=float(lon))
            break
    if point is None:
        return None

    phase = phase_of(launch, now)
    if phase is None:
        return None
    return LaunchSpec(
        key=str(launch.id),
        point=point,
        net=launch.net,
        window_start=launch.window_start or launch.net,
        window_end=launch.window_end or launch.net,
        phase=phase,
    )
