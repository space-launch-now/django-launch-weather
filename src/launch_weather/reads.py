"""Read helpers for the host, and orphan cleanup."""

from __future__ import annotations

from collections.abc import Iterable

from .common import State
from .models import LaunchWeather
from .queries import chunks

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
    for chunk in chunks(orphans, 500):
        deleted += LaunchWeather.objects.filter(launch_key__in=chunk).delete()[0]
    return deleted
