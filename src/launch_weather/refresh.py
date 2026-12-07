"""The refresh step: `forecast` rows for upcoming specs, `now` rows for in_progress ones."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta

from . import conf
from .common import HOURLY_MAX_POINTS, Source, State, row_fields, values
from .fetch import ask as fetch_ask
from .models import LaunchWeather
from .providers import Reading, WeatherProvider
from .queries import chunks, existing
from .registry import load_providers
from .results import RefreshResult
from .spec import LaunchSpec, horizon_end, nearest_hour, within_horizon


def cadence_seconds(spec: LaunchSpec, now: datetime) -> int | None:
    """Seconds between refreshes for one spec, or None when it gets no row."""
    cadence = conf.get("CADENCE")
    if spec.phase == "in_progress":
        return cadence["in_progress"]
    if spec.phase != "upcoming" or not within_horizon(spec.net, now):
        return None
    delta = spec.net - now
    if delta <= timedelta(hours=24):
        return cadence["within_24h"]
    if delta <= timedelta(days=7):
        return cadence["within_7d"]
    return cadence["within_horizon"]


def _is_due(spec, state, row, interval, now) -> bool:
    if row is None:
        return True
    if now - row.fetched_at >= timedelta(seconds=interval):
        return True
    # NET moved: the stored hour is no longer the NET hour.
    return state == State.FORECAST and row.valid_time != nearest_hour(spec.net)


def _hourly(readings: list[Reading], spec: LaunchSpec, centre: datetime) -> list[dict]:
    lo = spec.window_start - timedelta(hours=conf.get("HOURLY_BEFORE"))
    hi = spec.window_end + timedelta(hours=conf.get("HOURLY_AFTER"))
    picked = [r for r in readings if lo <= r.valid_time <= hi]
    picked.sort(key=lambda r: abs(r.valid_time - centre))
    picked = sorted(picked[:HOURLY_MAX_POINTS], key=lambda r: r.valid_time)
    return [{"valid_time": r.valid_time.isoformat(), **values(r)} for r in picked]


class Budget:
    """A cap on the requests one run may make. `limit=None` means no cap."""

    def __init__(self, limit: int | None = None) -> None:
        self.left = limit

    def take(self) -> bool:
        """Use one request. False when none is left."""
        if self.left is None:
            return True
        if self.left <= 0:
            return False
        self.left -= 1
        return True


def _fetch_in_batches(ask, pads, providers, result, budget):
    """Ask each provider for the pads it covers, in batches; fall through on failure.

    `ask(provider, points)` returns {pad_key: answer}. `budget` limits the requests.
    Returns the good answers as (provider, point, answer) and the pads that no provider served.
    """
    remaining = dict(pads)  # pad_key -> Point
    answers = []

    def on_request() -> None:
        result.requests += 1

    for provider in providers:
        mine = [p for p in remaining.values() if provider.covers(p)]
        for batch in chunks(mine, conf.get("BATCH_SIZE")):
            if not budget.take():
                result.truncated = True
                return answers, remaining
            answer = fetch_ask(
                provider, lambda p, batch=batch: ask(p, batch), on_request, result.count_error
            )
            if answer is None:
                continue
            for point in batch:
                if point.key in answer:
                    remaining.pop(point.key, None)
                    answers.append((provider, point, answer[point.key]))
    return answers, remaining


def _due_pads(groups, state, rows, now) -> dict[str, list[LaunchSpec]]:
    """The pads where at least one launch needs a fresh `state` row."""
    return {
        pad_key: group
        for pad_key, group in groups.items()
        if any(
            _is_due(s, state, rows.get((s.key, state)), cadence_seconds(s, now), now) for s in group
        )
    }


def _write_row(spec: LaunchSpec, state: str, fields: dict, result: RefreshResult) -> None:
    LaunchWeather.objects.update_or_create(launch_key=spec.key, state=state, defaults=fields)
    result.written += 1


def _refresh_forecasts(due, now, providers, result, budget) -> None:
    points = {k: g[0].point for k, g in due.items()}
    lo = min(
        min(s.window_start - timedelta(hours=conf.get("HOURLY_BEFORE")), nearest_hour(s.net))
        for g in due.values()
        for s in g
    )
    hi = max(
        max(s.window_end + timedelta(hours=conf.get("HOURLY_AFTER")), nearest_hour(s.net))
        for g in due.values()
        for s in g
    )
    hi = min(hi, horizon_end(now))
    lo = min(lo, hi)

    answers, left = _fetch_in_batches(
        lambda provider, batch: provider.forecast(batch, lo, hi), points, providers, result, budget
    )
    result.unresolved_pads += len(left)
    for provider, point, readings in answers:
        by_time = {r.valid_time: r for r in readings}
        for spec in due[point.key]:
            hour = nearest_hour(spec.net)
            reading = by_time.get(hour)
            if reading is None:
                result.skipped += 1
                continue
            fields = row_fields(reading, point, now, provider.name)
            fields.update(
                valid_time=hour, source=Source.MODEL, hourly=_hourly(readings, spec, hour)
            )
            _write_row(spec, State.FORECAST, fields, result)


def _refresh_now(due, now, providers, result, budget) -> None:
    points = {k: g[0].point for k, g in due.items()}
    answers, left = _fetch_in_batches(
        lambda provider, batch: provider.current(batch), points, providers, result, budget
    )
    result.unresolved_pads += len(left)
    for provider, point, reading in answers:
        for spec in due[point.key]:
            fields = row_fields(reading, point, now, provider.name)
            fields.update(valid_time=reading.valid_time, source=Source.MODEL, hourly=None)
            _write_row(spec, State.NOW, fields, result)


def refresh_due_forecasts(
    specs: Iterable[LaunchSpec],
    now: datetime,
    *,
    max_requests: int | None = None,
    providers: Sequence[WeatherProvider] | None = None,
) -> RefreshResult:
    """Refresh what is due: `forecast` rows for upcoming specs, `now` rows for in_progress.

    A pad is requested when any launch there is due; the answer then updates every launch at
    that pad that gets a row. Launches beyond the horizon get no row. A failing provider is
    counted and the next provider or batch goes on; the last good row stays.
    """
    result = RefreshResult()
    providers = load_providers() if providers is None else providers
    budget = Budget(max_requests)

    upcoming: dict[str, list[LaunchSpec]] = defaultdict(list)
    live: dict[str, list[LaunchSpec]] = defaultdict(list)
    for spec in specs:
        if spec.phase == "upcoming":
            if cadence_seconds(spec, now) is None:
                result.skipped += 1
            else:
                upcoming[spec.point.key].append(spec)
        elif spec.phase == "in_progress":
            live[spec.point.key].append(spec)

    rows = existing(
        (s.key for group in (*upcoming.values(), *live.values()) for s in group),
        [State.FORECAST, State.NOW],
    )

    for groups, state, refresh in (
        (upcoming, State.FORECAST, _refresh_forecasts),
        (live, State.NOW, _refresh_now),
    ):
        due = _due_pads(groups, state, rows, now)
        if due:
            refresh(due, now, providers, result, budget)
    return result
