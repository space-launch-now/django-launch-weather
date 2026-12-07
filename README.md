# django-launch-weather

A Django app that stores weather at the pad for rocket launches. For each launch it keeps up to
three rows:

- `forecast`: the forecast for the hour nearest the launch time (NET), updated in place.
- `now`: current conditions, while the launch is in progress, updated in place.
- `liftoff`: a record of the weather at launch, written once and never changed.

It fetches from a weather provider (Open-Meteo in version 1), stores SI units, and has **no job
runner, no views and no URLs**. Your project decides which launches exist and calls one function
from its own scheduler. The app has no foreign key to your launch model: a launch is a plain text
key, so it works with Launch Library, Terminus or any model with the same fields.

Supported: Python 3.13 and 3.14, Django 5.2.

## Install

From a Git tag (not on PyPI). The tag below is a placeholder; use the newest tag.

uv:

```toml
# pyproject.toml
[project]
dependencies = ["django-launch-weather"]

[tool.uv.sources]
django-launch-weather = { git = "https://github.com/space-launch-now/django-launch-weather", tag = "v0.1.0" }
```

Poetry:

```toml
[tool.poetry.dependencies]
django-launch-weather = { git = "https://github.com/space-launch-now/django-launch-weather.git", tag = "v0.1.0" }
```

The build needs `git` and network access to GitHub.

Then add the app and migrate:

```python
INSTALLED_APPS = [
    # ...
    "launch_weather",
]
```

```sh
python manage.py migrate launch_weather
```

## Settings

Set one dict, `LAUNCH_WEATHER`. Every key is optional.

| Key | Default | Meaning |
|---|---|---|
| `PROVIDERS` | `["open_meteo"]` | Provider names in order. A pad goes to the first provider that covers it; if that one fails, to the next. |
| `OPEN_METEO_API_KEY` | `""` | Paid Open-Meteo key. With a key the app uses the customer host. Read it from your own secret store. |
| `OPEN_METEO_BASE_URL` | `""` | Override the host (for a proxy or a test server). |
| `BATCH_SIZE` | `20` | Pads per request. |
| `HORIZON_DAYS` | `16` | Forecast days. A launch whose NET hour is later than the end of day `HORIZON_DAYS - 1` after today (UTC) gets no row. |
| `CADENCE` | see below | Seconds between refreshes, by distance to NET. |
| `HOURLY_BEFORE` | `6` | Hours before `window_start` in the `hourly` list of a forecast row. |
| `HOURLY_AFTER` | `6` | Hours after `window_end` in that list. The list holds at most 36 points. |
| `ARCHIVE_IFS_MODEL` | `"ecmwf_ifs"` | Open-Meteo archive model for 2017 on. Recorded against the paid host. |
| `ARCHIVE_ERA5_MODEL` | `"era5_seamless"` | Archive model before 2017. It returns every archive variable. `era5_land` returns temperature only. |
| `REQUEST_TIMEOUT` | `30` | Seconds. |

`CADENCE` defaults: `within_24h` 1800, `within_7d` 10800, `within_horizon` 21600,
`in_progress` 900. When you set `CADENCE`, give all four keys.

## Run it

Build one `LaunchSpec` per launch, then call `run_tick(specs, now)` every few minutes. Each call
refreshes what is due and freezes `liftoff` rows for launches that are `past`. It is safe to call
often: a row that is fresh costs no request.

Celery:

```python
from celery import shared_task
from django.utils import timezone
from launch_weather.services import run_tick, spec_from_launch


@shared_task
def weather_tick():
    now = timezone.now()
    launches = my_launch_queryset(now).select_related("pad__location", "status")
    specs = [spec for item in launches if (spec := spec_from_launch(item, now))]
    result = run_tick(specs, now)
    return {"requests": result.refresh.requests, "errors": result.refresh.errors}
```

Django-Q2: put the same function body in a plain function, for example
`myapp.tasks.weather_tick`, and schedule it:

```python
from django_q.models import Schedule

Schedule.objects.update_or_create(
    name="weather_tick",
    defaults={"func": "myapp.tasks.weather_tick", "schedule_type": Schedule.MINUTES, "minutes": 5},
)
```

Which launches to pass is your choice. A good query: launches with NET from 6 hours ago to
`HORIZON_DAYS` ahead, plus launches in the `past` phase from the last 48 hours that have no
`liftoff` row.

### What `run_tick` does

- Refreshes `forecast` rows for `upcoming` specs and `now` rows for `in_progress` specs.
- Groups launches by pad and sends one request per `BATCH_SIZE` pads.
- Writes no row for a launch beyond the horizon.
- Counts `RateLimited`, `OutOfCoverage` and other `ProviderError`s in the result and goes on.
  The last good row stays, with its old `fetched_at`.
- For `past` specs with no `liftoff` row: copies the `now` row if it is within 60 minutes of NET;
  else asks the provider for the hour nearest NET. If that gives nothing and NET was over 6 hours
  ago, it leaves the launch to `backfill_launches`.

Other functions in `launch_weather.services`:

- `refresh_due_forecasts(specs, now, *, max_requests=None)`: only the refresh step.
- `take_liftoff_snapshot(spec, now)`: one launch, idempotent. Call it from your own signal if you
  want the freeze sooner than the next tick.
- `backfill_launches(specs, *, since=None, force=False, now=None)` and
  `backfill_launch(spec, *, force=False, now=None)`: write
  `liftoff` rows with `source="archive"` from reanalysis data, one call per pad and day. Launches
  that have a row are skipped, so you can stop and run again. `force=True` replaces `archive`
  rows only; no call ever replaces a `model` row. `now` is the `fetched_at` of the rows written
  (default: the current time).

All of them take an optional `providers=[...]` list (for tests) and write times in UTC. Pass
`now` as an aware datetime.

### Row rules

- `forecast` and `now` rows are updated in place; `liftoff` is written once.
- `valid_time` is the hour nearest NET, half rounded up.
- `source` is `model`, or `archive` for a reanalysis value from the backfill. An `archive` value
  is a model grid value, not a reading at the pad.

## `spec_from_launch`

```python
from launch_weather.services import spec_from_launch

spec = spec_from_launch(launch, now)  # LaunchSpec or None
```

It reads plain attributes, so any Launch Library style object works: `id`, `net`,
`window_start`, `window_end`, `status.id` (or `status_id`), `pad.id`, `pad.latitude`,
`pad.longitude`, `pad.location.latitude`, `pad.location.longitude`, `pad.location.timezone_name`.
It imports no model.

`launch_key` is `str(launch.id)`. The point key is `str(pad.id)`. The point is the pad; when the
pad has no coordinates it is the location.

**It returns `None`, so the launch gets no weather, when:**

- the location has no `timezone_name` (sea and air-launch placeholders, the Moon);
- neither the pad nor the location has coordinates;
- `net` is missing;
- the phase function returns `None`.

**Default phase** (`default_phase`, with Launch Library status ids):

| Phase | Rule |
|---|---|
| `past` | status 3, 4, 7, 9 or 6 (In Flight: the rocket has left the pad) |
| `in_progress` | status 1, 2, 5 or 8, and `now >= window_start`, until 6 hours after `window_end` |
| `upcoming` | status 1, 2, 5 or 8, `now < window_start`, and NET inside the horizon |
| none | any other status; an open launch more than 6 hours past its window; an upcoming launch beyond the horizon. No weather. |

Pass your own mapping with `spec_from_launch(launch, now, phase_of=my_phase)`, where
`my_phase(launch, now)` returns `"upcoming"`, `"in_progress"`, `"past"` or `None`.

## Read helpers

```python
from launch_weather.services import best_snapshot, best_snapshots

row = best_snapshot(str(launch.id))  # LaunchWeather or None
rows = best_snapshots([str(item.id) for item in launches])  # {launch_key: row}, one query
```

The row to show is `liftoff` if it exists, else `now`, else `forecast`. Use `fetched_at` to show
how old a row is. The fields are in SI units: `temperature_c`, `wind_speed_ms`, `wind_gust_ms`,
`wind_direction_deg`, `cloud_cover_pct` (and `cloud_low_pct`, `cloud_mid_pct`, `cloud_high_pct`),
`precip_probability_pct`, `weather_code` (WMO; 95 to 99 mean thunderstorm). Any value may be null.
There is no thunder percent.

## Cleanup

Rows of a deleted launch stay, because the app has no foreign key. From time to time call:

```python
from launch_weather.services import cleanup_orphans

deleted = cleanup_orphans(str(pk) for pk in Launch.objects.values_list("id", flat=True))
```

It deletes every row whose `launch_key` is not in the list and returns the count. An empty list
raises `ValueError` (it would delete everything) unless you pass `allow_empty=True`.

## Credit: Open-Meteo

Open-Meteo data is licensed CC BY 4.0. **Show a link next to every place the data appears**, with
the text "Weather: Open-Meteo" linking to <https://open-meteo.com/>:

```python
from launch_weather.services import credit

c = credit("open_meteo")  # Credit(text="Weather: Open-Meteo", url="https://open-meteo.com/")
```

Open-Meteo's free API is for non-commercial use only. A site or app with ads or subscriptions is
commercial use and needs a paid key (`OPEN_METEO_API_KEY`). Check their terms before you deploy.

## Development

```sh
make test   # uv run pytest
make lint   # ruff check and ruff format --check
```

Tests make no network call: they use a stub `requests` adapter and recorded Open-Meteo replies (see `tests/fixtures/README.md`).

## Licence

Apache 2.0.
