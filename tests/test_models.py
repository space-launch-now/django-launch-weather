from datetime import UTC, datetime

import pytest
from django.db import IntegrityError

from launch_weather.models import LaunchWeather

NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


def make(**kw):
    base = dict(
        launch_key="abc",
        state="forecast",
        valid_time=NOW,
        fetched_at=NOW,
        latitude=28.5,
        longitude=-80.5,
        source="model",
        provider="open_meteo",
        model_name="best_match",
    )
    return LaunchWeather.objects.create(**(base | kw))


@pytest.mark.django_db
def test_nullable_values_and_hourly():
    row = make(hourly=[{"valid_time": "2026-12-06T12:00:00Z", "temperature_c": 1.0}])
    row.refresh_from_db()
    assert row.temperature_c is None
    assert row.weather_code is None
    assert row.hourly[0]["temperature_c"] == 1.0


@pytest.mark.django_db
def test_unique_per_launch_and_state():
    make()
    make(state="now")
    make(launch_key="other")
    with pytest.raises(IntegrityError):
        make()


def test_no_removed_fields():
    names = {f.name for f in LaunchWeather._meta.get_fields()}
    assert "approximate" not in names
    assert not any("thunder" in n for n in names)
    assert {"launch_key", "state", "hourly", "model_name"} <= names


def test_index_names():
    assert {i.name for i in LaunchWeather._meta.indexes} == {
        "lw_state_fetched_idx",
        "lw_launch_key_idx",
    }


@pytest.mark.django_db
def test_migrations_match_models():
    from django.core.management import call_command

    call_command("makemigrations", "launch_weather", check=True, dry_run=True)
