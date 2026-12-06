"""Row lookups the service modules share."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from .models import LaunchWeather


def chunks(items: Sequence, size: int):
    for i in range(0, len(items), max(size, 1)):
        yield items[i : i + size]


def existing(keys: Iterable[str], states: Sequence[str]) -> dict[tuple[str, str], LaunchWeather]:
    rows = {}
    for chunk in chunks(sorted(set(keys)), 500):
        for row in LaunchWeather.objects.filter(launch_key__in=chunk, state__in=states):
            rows[(row.launch_key, row.state)] = row
    return rows


def existing_one(key: str, state: str) -> LaunchWeather | None:
    return existing([key], [state]).get((key, state))
