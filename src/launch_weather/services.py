"""Service functions. The host calls these from its own scheduler; no runner lives here.

Every function that writes takes `now` (UTC, aware) so tests need no clock. Each also takes an
optional `providers` list; by default the providers named in the PROVIDERS setting are built.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from django.db import IntegrityError, transaction

from . import conf
from .models import LaunchWeather
from .providers import (
    Credit,
    NotSupported,
    OpenMeteoProvider,
    OutOfCoverage,
    Point,
    ProviderError,
    RateLimited,
    Reading,
    WeatherProvider,
)
from .spec import (
    LaunchSpec,
    default_phase,
    horizon_end,
    nearest_hour,
    spec_from_launch,
    within_horizon,
)

__all__ = [
    "BackfillResult",
    "LaunchSpec",
    "RefreshResult",
    "TickResult",
    "backfill_launch",
    "backfill_launches",
    "best_snapshot",
    "best_snapshots",
    "cleanup_orphans",
    "credit",
    "default_phase",
    "load_providers",
    "refresh_due_forecasts",
    "run_tick",
    "spec_from_launch",
    "take_liftoff_snapshot",
]

PROVIDER_CLASSES = {OpenMeteoProvider.name: OpenMeteoProvider}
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


# -- results -----------------------------------------------------------------


@dataclass
class RefreshResult:
    requests: int = 0
    written: int = 0
    skipped: int = 0  # specs with no row: beyond the horizon, or the provider lacked the hour
    errors: int = 0  # all failed requests; the three below are parts of it
    rate_limited: int = 0
    out_of_coverage: int = 0
    provider_errors: int = 0
    unresolved_pads: int = 0  # pads that no provider could serve this tick
    truncated: bool = False  # stopped early by max_requests

    def count_error(self, exc: ProviderError) -> None:
        self.errors += 1
        if isinstance(exc, RateLimited):
            self.rate_limited += 1
        elif isinstance(exc, OutOfCoverage):
            self.out_of_coverage += 1
        else:
            self.provider_errors += 1


@dataclass
class TickResult:
    refresh: RefreshResult = field(default_factory=RefreshResult)
    liftoff_written: int = 0
    liftoff_pending: int = 0  # no row yet; the next tick tries again
    liftoff_left_for_backfill: int = 0  # no row, more than 6 h after NET
    liftoff_errors: int = 0
    liftoff_requests: int = 0


@dataclass
class BackfillResult:
    requests: int = 0
    written: int = 0
    replaced: int = 0  # archive rows replaced under force
    skipped_existing: int = 0
    no_data: int = 0
    not_supported: int = 0
    errors: int = 0


# -- providers ---------------------------------------------------------------


def load_providers() -> list[WeatherProvider]:
    """Build the providers named in PROVIDERS, in order."""
    out = []
    for name in conf.get("PROVIDERS"):
        try:
            out.append(PROVIDER_CLASSES[name]())
        except KeyError:
            raise ValueError(f"Unknown provider in PROVIDERS: {name}") from None
    return out


def credit(provider: str | WeatherProvider) -> Credit:
    """The credit text and link to show next to a provider's data."""
    if isinstance(provider, str):
        try:
            return PROVIDER_CLASSES[provider].credit
        except KeyError:
            raise ValueError(f"Unknown weather provider: {provider}") from None
    return provider.credit


# -- helpers -----------------------------------------------------------------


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


def cadence_seconds(spec: LaunchSpec, now: datetime) -> int | None:
    """Seconds between refreshes for one spec, or None when it gets no row (plan section 7)."""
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


def _existing(keys: Iterable[str], states: Sequence[str]) -> dict[tuple[str, str], LaunchWeather]:
    rows = {}
    for chunk in _chunks(sorted(set(keys)), 500):
        for row in LaunchWeather.objects.filter(launch_key__in=chunk, state__in=states):
            rows[(row.launch_key, row.state)] = row
    return rows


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
    return [{"valid_time": r.valid_time.isoformat(), **_values(r)} for r in picked]


def _fetch_in_batches(ask, pads, providers, result, budget):
    """Ask each provider for the pads it covers, in batches; fall through on failure.

    `ask(provider, points)` returns {pad_key: answer}. `budget` is a one-item list with the
    requests left, or None for no cap. Returns the good answers as (provider, point, answer)
    and the pads that no provider served.
    """
    remaining = dict(pads)  # pad_key -> Point
    answers = []
    for provider in providers:
        mine = [p for p in remaining.values() if provider.covers(p)]
        for batch in _chunks(mine, conf.get("BATCH_SIZE")):
            if budget is not None and budget[0] <= 0:
                result.truncated = True
                return answers, remaining
            if budget is not None:
                budget[0] -= 1
            result.requests += 1
            try:
                answer = ask(provider, batch)
            except ProviderError as exc:
                result.count_error(exc)
                continue
            for point in batch:
                if point.key in answer:
                    remaining.pop(point.key, None)
                    answers.append((provider, point, answer[point.key]))
    return answers, remaining


# -- refresh -----------------------------------------------------------------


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
    budget = None if max_requests is None else [max_requests]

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

    rows = _existing(
        (s.key for group in (*upcoming.values(), *live.values()) for s in group),
        [State.FORECAST, State.NOW],
    )

    def due_pads(groups, state):
        out = {}
        for pad_key, group in groups.items():
            if any(
                _is_due(s, state, rows.get((s.key, state)), cadence_seconds(s, now), now)
                for s in group
            ):
                out[pad_key] = group
        return out

    # Forecast rows.
    due = due_pads(upcoming, State.FORECAST)
    if due:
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

        def ask(provider, batch):
            return provider.forecast(batch, lo, hi)

        answers, left = _fetch_in_batches(ask, points, providers, result, budget)
        result.unresolved_pads += len(left)
        for provider, point, readings in answers:
            by_time = {r.valid_time: r for r in readings}
            for spec in due[point.key]:
                hour = nearest_hour(spec.net)
                reading = by_time.get(hour)
                if reading is None:
                    result.skipped += 1
                    continue
                fields = _row_fields(reading, point, now, provider.name)
                fields.update(
                    valid_time=hour, source=Source.MODEL, hourly=_hourly(readings, spec, hour)
                )
                LaunchWeather.objects.update_or_create(
                    launch_key=spec.key, state=State.FORECAST, defaults=fields
                )
                result.written += 1

    # Now rows.
    due = due_pads(live, State.NOW)
    if due:
        points = {k: g[0].point for k, g in due.items()}
        answers, left = _fetch_in_batches(
            lambda provider, batch: provider.current(batch), points, providers, result, budget
        )
        result.unresolved_pads += len(left)
        for provider, point, reading in answers:
            for spec in due[point.key]:
                fields = _row_fields(reading, point, now, provider.name)
                fields.update(valid_time=reading.valid_time, source=Source.MODEL, hourly=None)
                LaunchWeather.objects.update_or_create(
                    launch_key=spec.key, state=State.NOW, defaults=fields
                )
                result.written += 1

    return result


# -- liftoff -----------------------------------------------------------------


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
    existing = LaunchWeather.objects.filter(launch_key=spec.key, state=State.LIFTOFF).first()
    if existing:
        return existing
    hour = nearest_hour(spec.net)

    now_row = LaunchWeather.objects.filter(launch_key=spec.key, state=State.NOW).first()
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
    if providers is None:
        existing = LaunchWeather.objects.filter(launch_key=spec.key, state=State.LIFTOFF).first()
        if existing:
            return existing
        providers = load_providers()
    return _take_liftoff(spec, now, providers, None)


# -- tick --------------------------------------------------------------------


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
    done = {
        row.launch_key
        for chunk in _chunks([s.key for s in past], 500)
        for row in LaunchWeather.objects.filter(launch_key__in=chunk, state=State.LIFTOFF)
    }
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


# -- backfill ----------------------------------------------------------------


def backfill_launches(
    specs: Iterable[LaunchSpec],
    *,
    since: datetime | date | None = None,
    force: bool = False,
    providers: Sequence[WeatherProvider] | None = None,
) -> BackfillResult:
    """Write `liftoff` rows (`source=archive`) for past launches that have none.

    Groups by pad and day: one archive call per group. A launch that has a row is skipped, so a
    stopped run can be repeated. `since` drops launches with NET before it. `force=True`
    replaces rows whose source is `archive`; a `model` row is never replaced.
    """
    result = BackfillResult()
    providers = load_providers() if providers is None else providers
    cutoff = since.date() if isinstance(since, datetime) else since
    pending = [
        s
        for s in specs
        if s.phase == "past" and (cutoff is None or s.net.astimezone(UTC).date() >= cutoff)
    ]
    existing = {
        row.launch_key: row
        for chunk in _chunks([s.key for s in pending], 500)
        for row in LaunchWeather.objects.filter(launch_key__in=chunk, state=State.LIFTOFF)
    }

    groups: dict[tuple[str, date], list[LaunchSpec]] = defaultdict(list)
    for spec in pending:
        row = existing.get(spec.key)
        if row is not None and not (force and row.source == Source.ARCHIVE):
            result.skipped_existing += 1
            continue
        groups[(spec.point.key, nearest_hour(spec.net).date())].append(spec)

    for (_, day), group in groups.items():
        point = group[0].point
        readings = None
        for provider in providers:
            if not provider.covers(point):
                continue
            result.requests += 1
            try:
                readings = provider.archive(point, day, day)
                provider_name = provider.name
                break
            except NotSupported:
                result.not_supported += 1
            except ProviderError:
                result.errors += 1
        if readings is None:
            continue
        by_time = {r.valid_time: r for r in readings}
        for spec in group:
            hour = nearest_hour(spec.net)
            reading = by_time.get(hour)
            if reading is None:
                result.no_data += 1
                continue
            fields = _row_fields(reading, spec.point, datetime.now(UTC), provider_name)
            fields.update(valid_time=hour, source=Source.ARCHIVE, hourly=None)
            row = existing.get(spec.key)
            if row is None:
                _, created = LaunchWeather.objects.get_or_create(
                    launch_key=spec.key, state=State.LIFTOFF, defaults=fields
                )
                if created:
                    result.written += 1
                else:
                    result.skipped_existing += 1
            else:
                updated = LaunchWeather.objects.filter(
                    launch_key=spec.key, state=State.LIFTOFF, source=Source.ARCHIVE
                ).update(**fields)
                result.replaced += updated
                result.skipped_existing += 0 if updated else 1
    return result


def backfill_launch(
    spec: LaunchSpec, *, force: bool = False, providers: Sequence[WeatherProvider] | None = None
) -> BackfillResult:
    """Backfill one launch (one archive call). Same rules as `backfill_launches`."""
    return backfill_launches([spec], force=force, providers=providers)


# -- read helpers ------------------------------------------------------------

_STATE_RANK = {State.LIFTOFF: 0, State.NOW: 1, State.FORECAST: 2}


def best_snapshots(keys: Iterable[str]) -> dict[str, LaunchWeather]:
    """One query. For each key: the liftoff row, else the now row, else the forecast row."""
    keys = {str(k) for k in keys}
    best: dict[str, LaunchWeather] = {}
    for row in LaunchWeather.objects.filter(launch_key__in=keys):
        current = best.get(row.launch_key)
        if current is None or _STATE_RANK[row.state] < _STATE_RANK[current.state]:
            best[row.launch_key] = row
    return best


def best_snapshot(launch_key: str) -> LaunchWeather | None:
    return best_snapshots([launch_key]).get(str(launch_key))


# -- cleanup -----------------------------------------------------------------


def cleanup_orphans(live_keys: Iterable[str], *, allow_empty: bool = False) -> int:
    """Delete rows whose launch_key is not in `live_keys`. Returns the number of rows deleted.

    The module has no foreign key to the host's launch model, so rows of a deleted launch stay
    until the host calls this with every launch key it still has. An empty `live_keys` would
    delete everything, so it raises ValueError unless `allow_empty=True`.
    """
    live = {str(k) for k in live_keys}
    if not live and not allow_empty:
        raise ValueError("live_keys is empty; pass allow_empty=True to delete every row")
    stored = set(LaunchWeather.objects.values_list("launch_key", flat=True).distinct())
    orphans = sorted(stored - live)
    deleted = 0
    for chunk in _chunks(orphans, 500):
        deleted += LaunchWeather.objects.filter(launch_key__in=chunk).delete()[0]
    return deleted
