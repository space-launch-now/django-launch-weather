"""Backfill: archive-based liftoff rows for past launches that have none."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime

from .common import Source, State, _existing, _row_fields
from .models import LaunchWeather
from .providers import NotSupported, ProviderError, WeatherProvider
from .registry import load_providers
from .results import BackfillResult
from .spec import LaunchSpec, nearest_hour


def backfill_launches(
    specs: Iterable[LaunchSpec],
    *,
    since: datetime | date | None = None,
    force: bool = False,
    providers: Sequence[WeatherProvider] | None = None,
    now: datetime | None = None,
) -> BackfillResult:
    """Write `liftoff` rows (`source=archive`) for past launches that have none.

    Groups by pad and day: one archive call per group. A launch that has a row is skipped, so a
    stopped run can be repeated. `since` drops launches with NET before it. `force=True`
    replaces rows whose source is `archive`; a `model` row is never replaced. `now` (UTC, aware)
    is the `fetched_at` of the rows written; it defaults to the current time.
    """
    result = BackfillResult()
    providers = load_providers() if providers is None else providers
    now = datetime.now(UTC) if now is None else now
    cutoff = since.date() if isinstance(since, datetime) else since
    pending = [
        s
        for s in specs
        if s.phase == "past" and (cutoff is None or s.net.astimezone(UTC).date() >= cutoff)
    ]
    existing = {
        key: row for (key, _), row in _existing([s.key for s in pending], [State.LIFTOFF]).items()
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
            fields = _row_fields(reading, spec.point, now, provider_name)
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
    spec: LaunchSpec,
    *,
    force: bool = False,
    providers: Sequence[WeatherProvider] | None = None,
    now: datetime | None = None,
) -> BackfillResult:
    """Backfill one launch (one archive call). Same rules as `backfill_launches`."""
    return backfill_launches([spec], force=force, providers=providers, now=now)
