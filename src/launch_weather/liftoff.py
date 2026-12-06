"""The liftoff row: frozen once per launch."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from django.db import IntegrityError, transaction

from .common import NOW_NEAR_NET, Source, State, fields_from_row, row_fields
from .models import LaunchWeather
from .providers import ProviderError, WeatherProvider
from .queries import existing_one
from .registry import load_providers
from .results import TickResult
from .spec import LaunchSpec, nearest_hour


def create_liftoff(spec: LaunchSpec, fields: dict) -> tuple[LaunchWeather, bool]:
    """Write the liftoff row once. A concurrent writer wins.

    Returns the row and whether this call created it.
    """
    try:
        with transaction.atomic():
            row = LaunchWeather.objects.create(
                launch_key=spec.key, state=State.LIFTOFF, **{"hourly": None, **fields}
            )
            return row, True
    except IntegrityError:
        return LaunchWeather.objects.get(launch_key=spec.key, state=State.LIFTOFF), False


def take_liftoff(spec, now, providers, tick: TickResult | None):
    """Freeze the liftoff row. `providers=None` builds them only when a call is needed."""
    existing = existing_one(spec.key, State.LIFTOFF)
    if existing:
        return existing
    hour = nearest_hour(spec.net)

    now_row = existing_one(spec.key, State.NOW)
    if now_row and abs(now_row.valid_time - spec.net) <= NOW_NEAR_NET:
        fields = fields_from_row(now_row)
        fields.update(valid_time=hour, source=Source.MODEL)
        return create_liftoff(spec, fields)[0]

    if providers is None:
        providers = load_providers()
    for provider in providers:
        if not provider.covers(spec.point):
            continue
        if tick:
            tick.liftoff_requests += 1
        try:
            readings = provider.forecast([spec.point], hour, hour).get(spec.point.key, [])
        except ProviderError:
            if tick:
                tick.liftoff_errors += 1
            continue
        reading = next((r for r in readings if r.valid_time == hour), None)
        if reading is None:
            continue
        fields = row_fields(reading, spec.point, now, provider.name)
        fields.update(valid_time=hour, source=Source.MODEL)
        return create_liftoff(spec, fields)[0]
    return None


def take_liftoff_snapshot(
    spec: LaunchSpec, now: datetime, *, providers: Sequence[WeatherProvider] | None = None
) -> LaunchWeather | None:
    """Freeze the liftoff row once. Idempotent.

    Order: an existing liftoff row (no call); a `now` row within 60 min of NET (copied, no call);
    else the provider's hour nearest NET (`source=model`). Returns None when none of these gave
    a row; a launch that left the list more than 6 h ago is then left to `backfill_launches`.
    Provider errors are swallowed here; `run_tick` counts them.
    """
    return take_liftoff(spec, now, providers, None)
