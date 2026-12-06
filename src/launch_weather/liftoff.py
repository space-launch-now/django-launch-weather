"""The liftoff row: frozen once per launch, then run_tick, the call a scheduler makes."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from django.db import IntegrityError, transaction

from .common import (
    LEFT_LIST_BACKFILL,
    NOW_NEAR_NET,
    VALUE_FIELDS,
    Source,
    State,
    _existing,
    _existing_one,
    _row_fields,
)
from .models import LaunchWeather
from .providers import ProviderError, WeatherProvider
from .refresh import refresh_due_forecasts
from .registry import load_providers
from .results import TickResult
from .spec import LaunchSpec, nearest_hour


def _create_liftoff(spec: LaunchSpec, fields: dict) -> LaunchWeather:
    """Write the liftoff row once. A concurrent writer wins; return whichever row exists."""
    try:
        with transaction.atomic():
            return LaunchWeather.objects.create(
                launch_key=spec.key, state=State.LIFTOFF, hourly=None, **fields
            )
    except IntegrityError:
        return LaunchWeather.objects.get(launch_key=spec.key, state=State.LIFTOFF)


def _take_liftoff(spec, now, providers, tick: TickResult | None):
    """Freeze the liftoff row. `providers=None` builds them only when a call is needed."""
    existing = _existing_one(spec.key, State.LIFTOFF)
    if existing:
        return existing
    hour = nearest_hour(spec.net)

    now_row = _existing_one(spec.key, State.NOW)
    if now_row and abs(now_row.valid_time - spec.net) <= NOW_NEAR_NET:
        fields = {name: getattr(now_row, name) for name in VALUE_FIELDS}
        fields.update(
            valid_time=hour,
            fetched_at=now_row.fetched_at,
            latitude=now_row.latitude,
            longitude=now_row.longitude,
            source=Source.MODEL,
            provider=now_row.provider,
            model_name=now_row.model_name,
        )
        return _create_liftoff(spec, fields)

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
        fields = _row_fields(reading, spec.point, now, provider.name)
        fields.update(valid_time=hour, source=Source.MODEL)
        return _create_liftoff(spec, fields)
    return None


def take_liftoff_snapshot(
    spec: LaunchSpec, now: datetime, *, providers: Sequence[WeatherProvider] | None = None
) -> LaunchWeather | None:
    """Freeze the liftoff row once. Idempotent.

    Order: an existing liftoff row (no call); a `now` row within 60 min of NET (copied, no call);
    else the provider's hour nearest NET (`source=model`). Returns None when none of these gave
    a row; a launch that left the list more than 6 h ago is then left to `backfill_launches`.
    Provider errors are swallowed here and count in `run_tick`.
    """
    return _take_liftoff(spec, now, providers, None)


def run_tick(
    specs: Iterable[LaunchSpec],
    now: datetime,
    *,
    max_requests: int | None = None,
    providers: Sequence[WeatherProvider] | None = None,
) -> TickResult:
    """The one call a scheduler makes: refresh what is due, then freeze liftoff rows."""
    specs = list(specs)
    providers = load_providers() if providers is None else providers
    tick = TickResult()
    tick.refresh = refresh_due_forecasts(specs, now, max_requests=max_requests, providers=providers)

    past = [s for s in specs if s.phase == "past"]
    done = {key for key, _ in _existing([s.key for s in past], [State.LIFTOFF])}
    for spec in past:
        if spec.key in done:
            continue
        if _take_liftoff(spec, now, providers, tick):
            tick.liftoff_written += 1
        elif now - spec.net > LEFT_LIST_BACKFILL:
            tick.liftoff_left_for_backfill += 1
        else:
            tick.liftoff_pending += 1
    return tick
