"""run_tick: the one call a scheduler makes."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from .common import LEFT_LIST_BACKFILL, State
from .liftoff import take_liftoff
from .providers import WeatherProvider
from .queries import existing
from .refresh import refresh_due_forecasts
from .registry import load_providers
from .results import TickResult
from .spec import LaunchSpec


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
    done = {key for key, _ in existing([s.key for s in past], [State.LIFTOFF])}
    for spec in past:
        if spec.key in done:
            continue
        row, outcome = take_liftoff(spec, now, providers)
        tick.liftoff_requests += outcome.requests
        tick.liftoff_errors += outcome.errors
        if row:
            tick.liftoff_written += 1
        elif now - spec.net > LEFT_LIST_BACKFILL:
            tick.liftoff_left_for_backfill += 1
        else:
            tick.liftoff_pending += 1
    return tick
