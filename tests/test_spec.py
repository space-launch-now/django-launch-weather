from datetime import UTC, datetime, timedelta

import pytest

from launch_weather.spec import default_phase, nearest_hour, spec_from_launch
from tests.fakes import NOW, launch


def test_pad_point_and_key_forms():
    spec = spec_from_launch(launch(), NOW)
    assert spec.key == "3f9c1b2e-0000-0000-0000-000000000001"
    assert spec.point.key == "7" and isinstance(spec.point.key, str)
    assert (spec.point.latitude, spec.point.longitude) == (28.5, -80.5)
    assert spec.phase == "upcoming"


def test_integer_ids_become_text():
    spec = spec_from_launch(launch(id=42, pad_id=9), NOW)
    assert spec.key == "42" and spec.point.key == "9"


def test_status_from_status_object():
    assert spec_from_launch(launch(status=3, status_as="object"), NOW).phase == "past"


@pytest.mark.parametrize("tz", [None, ""])
def test_no_timezone_gets_no_spec(tz):
    assert spec_from_launch(launch(tz=tz), NOW) is None


def test_pad_without_coordinates_uses_location_point():
    spec = spec_from_launch(launch(pad_lat=None, pad_lon=None), NOW)
    assert (spec.point.latitude, spec.point.longitude) == (28.4, -80.6)
    assert spec.point.key == "7"  # still the pad key


def test_half_a_pad_position_falls_back_to_location():
    spec = spec_from_launch(launch(pad_lat=28.5, pad_lon=None), NOW)
    assert spec.point.latitude == 28.4


def test_no_coordinates_anywhere():
    assert (
        spec_from_launch(launch(pad_lat=None, pad_lon=None, loc_lat=None, loc_lon=None), NOW)
        is None
    )


def test_no_pad_or_net():
    obj = launch()
    obj.pad = None
    assert spec_from_launch(obj, NOW) is None
    obj = launch()
    obj.net = None
    assert spec_from_launch(obj, NOW) is None


def test_custom_phase_of_and_none_phase():
    assert spec_from_launch(launch(), NOW, phase_of=lambda launch, now: "past").phase == "past"
    assert spec_from_launch(launch(), NOW, phase_of=lambda launch, now: None) is None


@pytest.mark.parametrize("sid", [3, 4, 7, 9, 6])
def test_past_statuses(sid):
    assert default_phase(launch(status=sid, net=NOW + timedelta(days=1)), NOW) == "past"


@pytest.mark.parametrize("sid", [1, 2, 5, 8])
def test_open_statuses_by_time(sid):
    net = NOW + timedelta(hours=3)
    assert default_phase(launch(status=sid, net=net), NOW) == "upcoming"
    started = launch(status=sid, net=NOW - timedelta(minutes=5))
    assert default_phase(started, NOW) == "in_progress"


def test_in_progress_ends_six_hours_after_window_end():
    net = NOW - timedelta(hours=8)
    obj = launch(net=net, window_start=net, window_end=NOW - timedelta(hours=6, minutes=-1))
    assert default_phase(obj, NOW) == "in_progress"
    obj = launch(net=net, window_start=net, window_end=NOW - timedelta(hours=6, minutes=1))
    assert default_phase(obj, NOW) is None


def test_upcoming_beyond_horizon_and_unknown_status():
    assert default_phase(launch(net=NOW + timedelta(days=40)), NOW) is None
    assert default_phase(launch(status=99), NOW) is None
    obj = launch()
    obj.status_id = None
    assert default_phase(obj, NOW) is None


def test_nearest_hour_rounds_half_up():
    at = lambda m: datetime(2026, 12, 6, 23, m, tzinfo=UTC)  # noqa: E731
    assert nearest_hour(at(29)) == datetime(2026, 12, 6, 23, tzinfo=UTC)
    assert nearest_hour(at(30)) == datetime(2026, 12, 7, 0, tzinfo=UTC)
