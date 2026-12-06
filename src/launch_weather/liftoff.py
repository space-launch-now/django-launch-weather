"""The liftoff row: frozen once per launch."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from django.db import IntegrityError, transaction

from .common import NOW_NEAR_NET, Source, State, fields_from_row, row_fields
from .fetch import first_answer
from .models import LaunchWeather
from .providers import ProviderError, Reading, WeatherProvider
from .queries import existing_one
from .registry import load_providers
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


@dataclass
class LiftoffOutcome:
    """The provider calls one `take_liftoff` made."""

    requests: int = 0
    errors: int = 0


def take_liftoff(spec, now, providers) -> tuple[LaunchWeather | None, LiftoffOutcome]:
    """Freeze the liftoff row. `providers=None` builds them only when a call is needed.

    Returns the row (None when no row could be made) and the calls made.
    """
    outcome = LiftoffOutcome()
    existing = existing_one(spec.key, State.LIFTOFF)
    if existing:
        return existing, outcome
    hour = nearest_hour(spec.net)

    now_row = existing_one(spec.key, State.NOW)
    if now_row and abs(now_row.valid_time - spec.net) <= NOW_NEAR_NET:
        fields = fields_from_row(now_row)
        fields.update(valid_time=hour, source=Source.MODEL)
        return create_liftoff(spec, fields)[0], outcome

    if providers is None:
        providers = load_providers()

    def on_request() -> None:
        outcome.requests += 1

    def on_error(_exc: ProviderError) -> None:
        outcome.errors += 1

    def forecast_hour(provider: WeatherProvider) -> Reading | None:
        readings = provider.forecast([spec.point], hour, hour).get(spec.point.key, [])
        return next((r for r in readings if r.valid_time == hour), None)

    found = first_answer(providers, spec.point, forecast_hour, on_request, on_error)
    if found is None:
        return None, outcome
    provider, reading = found
    fields = row_fields(reading, spec.point, now, provider.name)
    fields.update(valid_time=hour, source=Source.MODEL)
    return create_liftoff(spec, fields)[0], outcome


def take_liftoff_snapshot(
    spec: LaunchSpec, now: datetime, *, providers: Sequence[WeatherProvider] | None = None
) -> LaunchWeather | None:
    """Freeze the liftoff row once. Idempotent.

    Order: an existing liftoff row (no call); a `now` row within 60 min of NET (copied, no call);
    else the provider's hour nearest NET (`source=model`). Returns None when none of these gave
    a row; a launch that left the list more than 6 h ago is then left to `backfill_launches`.
    Provider errors are swallowed here; `run_tick` counts them.
    """
    return take_liftoff(spec, now, providers)[0]
