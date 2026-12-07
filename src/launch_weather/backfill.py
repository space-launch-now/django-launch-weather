"""Backfill: archive-based liftoff rows for past launches that have none."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime

from .common import Source, State, row_fields
from .fetch import first_answer
from .liftoff import create_liftoff
from .models import LaunchWeather
from .providers import NotSupported, Point, ProviderError, Reading, WeatherProvider
from .queries import existing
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
    have = {
        key: row for (key, _), row in existing([s.key for s in pending], [State.LIFTOFF]).items()
    }

    groups = _group_by_pad_day(pending, have, force, result)
    for (_, day), group in groups.items():
        fetched = _fetch_archive(group[0].point, day, providers, result)
        if fetched is None:
            continue
        provider_name, readings = fetched
        by_time = {r.valid_time: r for r in readings}
        for spec in group:
            hour = nearest_hour(spec.net)
            reading = by_time.get(hour)
            if reading is None:
                result.no_data += 1
                continue
            fields = row_fields(reading, spec.point, now, provider_name)
            fields.update(valid_time=hour, source=Source.ARCHIVE, hourly=None)
            _write_archive_row(spec, fields, have.get(spec.key), result)
    return result


def _group_by_pad_day(
    pending: list[LaunchSpec], have: dict, force: bool, result: BackfillResult
) -> dict[tuple[str, date], list[LaunchSpec]]:
    """Group the launches that need a row by pad and day; count the ones that are skipped."""
    groups: dict[tuple[str, date], list[LaunchSpec]] = defaultdict(list)
    for spec in pending:
        row = have.get(spec.key)
        if row is not None and not (force and row.source == Source.ARCHIVE):
            result.skipped_existing += 1
            continue
        groups[(spec.point.key, nearest_hour(spec.net).date())].append(spec)
    return groups


def _fetch_archive(
    point: Point, day: date, providers: Sequence[WeatherProvider], result: BackfillResult
) -> tuple[str, list[Reading]] | None:
    """The first provider's archive readings for the day, as (provider name, readings)."""

    def on_request() -> None:
        result.requests += 1

    def on_error(exc: ProviderError) -> None:
        if isinstance(exc, NotSupported):
            result.not_supported += 1
        else:
            result.errors += 1

    found = first_answer(
        providers, point, lambda p: p.archive(point, day, day), on_request, on_error
    )
    if found is None:
        return None
    provider, readings = found
    return provider.name, readings


def _write_archive_row(
    spec: LaunchSpec, fields: dict, row: LaunchWeather | None, result: BackfillResult
) -> None:
    """Create the archive row, or replace the one that was there (`row` is the existing row)."""
    if row is None:
        _, created = create_liftoff(spec, fields)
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


def backfill_launch(
    spec: LaunchSpec,
    *,
    force: bool = False,
    providers: Sequence[WeatherProvider] | None = None,
    now: datetime | None = None,
) -> BackfillResult:
    """Backfill one launch (one archive call). Same rules as `backfill_launches`."""
    return backfill_launches([spec], force=force, providers=providers, now=now)
