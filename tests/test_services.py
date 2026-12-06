from datetime import UTC, date, datetime, timedelta

import pytest

from launch_weather import services
from launch_weather.models import LaunchWeather
from launch_weather.providers import OpenMeteoProvider, ProviderError, RateLimited
from tests.fakes import NOW, FakeProvider, make_spec
from tests.stub import load

pytestmark = pytest.mark.django_db

S = LaunchWeather.State


def row(key, state):
    return LaunchWeather.objects.get(launch_key=key, state=state)


def make_row(key, state, **kw):
    fields = dict(
        launch_key=key,
        state=state,
        valid_time=NOW,
        fetched_at=NOW,
        latitude=1.0,
        longitude=2.0,
        source="model",
        provider="fake",
        model_name="m",
    )
    fields.update(kw)
    return LaunchWeather.objects.create(**fields)


# -- refresh and tick --------------------------------------------------------


def test_tick_writes_forecast_row_with_hourly():
    fake = FakeProvider()
    spec = make_spec(net=NOW + timedelta(hours=5, minutes=40), window=2)
    result = services.run_tick([spec], NOW, providers=[fake])

    assert result.refresh.requests == 1 and result.refresh.written == 1
    r = row("L1", S.FORECAST)
    assert r.valid_time == datetime(2026, 12, 6, 18, tzinfo=UTC)  # 17:40 rounds up
    assert r.fetched_at == NOW and r.source == "model" and r.provider == "fake"
    assert r.temperature_c == 18.0 and r.latitude == 28.5
    # window 17:40-19:40, 6 h either side, hourly points from 11:40 to 01:40
    assert 1 < len(r.hourly) <= 36
    assert r.hourly[0]["valid_time"] < r.hourly[-1]["valid_time"]
    assert "temperature_c" in r.hourly[0]


def test_hourly_is_capped_at_36_points():
    spec = make_spec(net=NOW + timedelta(hours=5), window=40)
    services.run_tick([spec], NOW, providers=[FakeProvider()])
    assert len(row("L1", S.FORECAST).hourly) == 36


def test_fresh_row_is_not_refreshed_until_due():
    fake = FakeProvider()
    spec = make_spec()  # within 24 h: every 30 min
    services.run_tick([spec], NOW, providers=[fake])
    services.run_tick([spec], NOW + timedelta(minutes=29), providers=[fake])
    assert len(fake.calls) == 1
    services.run_tick([spec], NOW + timedelta(minutes=30), providers=[fake])
    assert len(fake.calls) == 2
    assert LaunchWeather.objects.count() == 1  # updated in place


def test_cadence_by_distance():
    day2 = make_spec("A", "pa", net=NOW + timedelta(days=2))
    day10 = make_spec("B", "pb", net=NOW + timedelta(days=10))
    assert services.cadence_seconds(day2, NOW) == 3 * 3600
    assert services.cadence_seconds(day10, NOW) == 6 * 3600
    assert services.cadence_seconds(make_spec(phase="in_progress"), NOW) == 900
    assert services.cadence_seconds(make_spec(phase="past"), NOW) is None


def test_moved_net_refreshes_before_interval():
    fake = FakeProvider()
    services.run_tick([make_spec(net=NOW + timedelta(hours=5))], NOW, providers=[fake])
    moved = make_spec(net=NOW + timedelta(hours=8))
    services.run_tick([moved], NOW + timedelta(minutes=1), providers=[fake])
    assert len(fake.calls) == 2
    assert row("L1", S.FORECAST).valid_time == NOW + timedelta(hours=8)


def test_beyond_horizon_gets_no_row_and_no_call():
    fake = FakeProvider()
    result = services.run_tick([make_spec(net=NOW + timedelta(days=17))], NOW, providers=[fake])
    assert fake.calls == [] and result.refresh.skipped == 1
    assert LaunchWeather.objects.count() == 0


def test_in_progress_gets_now_row():
    fake = FakeProvider()
    services.run_tick([make_spec(phase="in_progress", net=NOW)], NOW, providers=[fake])
    r = row("L1", S.NOW)
    assert fake.kinds() == ["current"]
    assert r.valid_time == NOW.replace(minute=15) and r.hourly is None
    assert not LaunchWeather.objects.filter(state=S.FORECAST).exists()


def test_launches_at_one_pad_share_one_request():
    fake = FakeProvider()
    a = make_spec("A", "pad-1")
    b = make_spec("B", "pad-1", net=NOW + timedelta(hours=9))
    services.run_tick([a, b], NOW, providers=[fake])
    assert len(fake.calls) == 1 and fake.calls[0][1] == ["pad-1"]
    assert LaunchWeather.objects.count() == 2


def test_one_request_per_batch_of_pads(settings):
    settings.LAUNCH_WEATHER = {"BATCH_SIZE": 2}
    fake = FakeProvider()
    specs = [make_spec(f"L{i}", f"pad-{i}") for i in range(5)]
    result = services.run_tick(specs, NOW, providers=[fake])
    assert [len(c[1]) for c in fake.calls] == [2, 2, 1]
    assert result.refresh.written == 5


def test_max_requests_stops_the_tick(settings):
    settings.LAUNCH_WEATHER = {"BATCH_SIZE": 1}
    fake = FakeProvider()
    specs = [make_spec(f"L{i}", f"pad-{i}") for i in range(3)]
    result = services.refresh_due_forecasts(specs, NOW, max_requests=2, providers=[fake])
    assert result.requests == 2 and result.truncated and result.written == 2


def test_provider_errors_are_counted_and_the_tick_goes_on(settings):
    settings.LAUNCH_WEATHER = {"BATCH_SIZE": 1}
    fake = FakeProvider(errors=[RateLimited(), ProviderError("boom")])
    specs = [make_spec(f"L{i}", f"pad-{i}") for i in range(3)]
    result = services.run_tick(specs, NOW, providers=[fake]).refresh
    assert (result.errors, result.rate_limited, result.provider_errors) == (2, 1, 1)
    assert result.written == 1 and result.unresolved_pads == 2


def test_429_from_open_meteo_is_counted_and_next_batch_is_written(stub, settings):
    settings.LAUNCH_WEATHER = {"BATCH_SIZE": 1}
    session, adapter = stub
    adapter.queue({"error": True, "reason": "slow down"}, status=429, headers={"Retry-After": "3"})
    adapter.queue(load("forecast_one_pad"))
    now = datetime(2026, 12, 6, 0, 30, tzinfo=UTC)
    net = datetime(2026, 12, 6, 3, 10, tzinfo=UTC)
    specs = [make_spec("L1", "pad-a", net=net), make_spec("L2", "pad-b", net=net)]

    result = services.run_tick(specs, now, providers=[OpenMeteoProvider(session)])

    assert result.refresh.rate_limited == 1 and result.refresh.errors == 1
    assert result.refresh.requests == 2 and result.refresh.written == 1
    assert not LaunchWeather.objects.filter(launch_key="L1").exists()
    r = row("L2", S.FORECAST)
    assert r.provider == "open_meteo" and r.model_name == "best_match"
    assert r.valid_time == datetime(2026, 12, 6, 3, tzinfo=UTC)


def test_failure_keeps_the_last_good_row():
    spec = make_spec()
    services.run_tick([spec], NOW, providers=[FakeProvider()])
    later = NOW + timedelta(hours=1)
    result = services.run_tick([spec], later, providers=[FakeProvider(errors=[ProviderError()])])
    assert result.refresh.errors == 1
    r = row("L1", S.FORECAST)
    assert r.fetched_at == NOW and r.temperature_c == 17.0


def test_falls_through_to_the_next_provider():
    first = FakeProvider("first", errors=[ProviderError()])
    second = FakeProvider("second")
    result = services.run_tick([make_spec()], NOW, providers=[first, second])
    assert row("L1", S.FORECAST).provider == "second"
    assert result.refresh.errors == 1 and result.refresh.unresolved_pads == 0


def test_provider_that_does_not_cover_is_skipped():
    skip, use = FakeProvider("skip", covers=False), FakeProvider("use")
    services.run_tick([make_spec()], NOW, providers=[skip, use])
    assert skip.calls == [] and row("L1", S.FORECAST).provider == "use"


# -- liftoff -----------------------------------------------------------------


def test_liftoff_frozen_once_and_second_run_writes_none():
    fake = FakeProvider()
    net = NOW - timedelta(minutes=10)
    spec = make_spec(phase="past", net=net)

    first = services.run_tick([spec], NOW, providers=[fake])
    assert first.liftoff_written == 1
    r = row("L1", S.LIFTOFF)
    assert r.source == "model" and r.valid_time == NOW  # 11:50 rounds up to 12:00
    assert r.hourly is None

    calls = len(fake.calls)
    second = services.run_tick([spec], NOW + timedelta(minutes=5), providers=[fake])
    assert second.liftoff_written == 0 and len(fake.calls) == calls
    assert LaunchWeather.objects.filter(state=S.LIFTOFF).count() == 1
    assert services.take_liftoff_snapshot(spec, NOW, providers=[fake]).pk == r.pk


def test_liftoff_copies_a_now_row_near_net_without_a_call():
    fake = FakeProvider()
    net = NOW - timedelta(minutes=20)
    make_row("L1", S.NOW, valid_time=NOW - timedelta(minutes=45), temperature_c=11.5)
    spec = make_spec(phase="past", net=net)
    r = services.take_liftoff_snapshot(spec, NOW, providers=[fake])
    assert fake.calls == [] and r.state == S.LIFTOFF and r.temperature_c == 11.5
    assert r.source == "model"


def test_liftoff_ignores_a_now_row_far_from_net():
    fake = FakeProvider()
    make_row("L1", S.NOW, valid_time=NOW - timedelta(minutes=90), temperature_c=99.0)
    spec = make_spec(phase="past", net=NOW - timedelta(minutes=10))
    r = services.take_liftoff_snapshot(spec, NOW, providers=[fake])
    assert fake.kinds() == ["forecast"] and r.temperature_c != 99.0


def test_liftoff_left_for_backfill_when_provider_lacks_the_hour():
    fake = FakeProvider(lacks_hours=True)
    old = make_spec("OLD", "p1", phase="past", net=NOW - timedelta(hours=7))
    recent = make_spec("NEW", "p2", phase="past", net=NOW - timedelta(hours=1))
    result = services.run_tick([old, recent], NOW, providers=[fake])
    assert result.liftoff_written == 0
    assert result.liftoff_left_for_backfill == 1 and result.liftoff_pending == 1
    assert LaunchWeather.objects.count() == 0


def test_liftoff_provider_error_is_counted():
    fake = FakeProvider(errors=[ProviderError()])
    result = services.run_tick([make_spec(phase="past", net=NOW)], NOW, providers=[fake])
    assert result.liftoff_errors == 1 and result.liftoff_pending == 1


# -- backfill ----------------------------------------------------------------

OLD_NET = datetime(2024, 3, 10, 2, 20, tzinfo=UTC)


def past(key, pad="pad-1", net=OLD_NET):
    return make_spec(key, pad, phase="past", net=net)


def test_backfill_writes_archive_rows_one_call_per_pad_and_day():
    fake = FakeProvider()
    specs = [
        past("A"),
        past("B", net=OLD_NET + timedelta(hours=3)),  # same pad, same day
        past("C", pad="pad-2"),
        past("D", net=OLD_NET + timedelta(days=1)),
    ]
    result = services.backfill_launches(specs, providers=[fake])
    assert result.requests == 3 and result.written == 4
    r = row("A", S.LIFTOFF)
    assert r.source == "archive" and r.model_name == "archive_model"
    assert r.valid_time == datetime(2024, 3, 10, 2, tzinfo=UTC)
    assert fake.calls[0] == ("archive", "pad-1", date(2024, 3, 10), date(2024, 3, 10))


def test_backfill_skips_launches_with_a_row_and_can_be_repeated():
    fake = FakeProvider()
    make_row("A", S.LIFTOFF, source="model", temperature_c=1.0)
    result = services.backfill_launches([past("A"), past("B")], providers=[fake])
    assert result.skipped_existing == 1 and result.written == 1
    assert row("A", S.LIFTOFF).temperature_c == 1.0
    again = services.backfill_launches([past("A"), past("B")], providers=[fake])
    assert again.requests == 0 and again.skipped_existing == 2


def test_force_replaces_archive_rows_only():
    fake = FakeProvider()
    make_row("ARCH", S.LIFTOFF, source="archive", temperature_c=1.0)
    make_row("MODEL", S.LIFTOFF, source="model", temperature_c=77.0)
    specs = [past("ARCH"), past("MODEL"), past("NEW")]

    plain = services.backfill_launches(specs, providers=[fake])
    assert plain.written == 1 and plain.replaced == 0
    assert row("ARCH", S.LIFTOFF).temperature_c == 1.0

    forced = services.backfill_launches(specs, force=True, providers=[fake])
    assert forced.replaced == 2 and forced.skipped_existing == 1  # NEW is archive now too
    assert row("ARCH", S.LIFTOFF).temperature_c == 2.0
    assert row("MODEL", S.LIFTOFF).temperature_c == 77.0  # a model row is never replaced


def test_backfill_since_and_phase_filter():
    fake = FakeProvider()
    recent_net = datetime(2025, 6, 1, 5, tzinfo=UTC)
    specs = [past("OLD"), past("RECENT", net=recent_net), make_spec("UP")]
    result = services.backfill_launches(
        specs, since=datetime(2025, 1, 1, tzinfo=UTC), providers=[fake]
    )
    assert result.written == 1
    assert LaunchWeather.objects.get().launch_key == "RECENT"


def test_backfill_not_supported_and_errors_are_counted():
    result = services.backfill_launches([past("A")], providers=[FakeProvider(archive=False)])
    assert result.not_supported == 1 and result.written == 0
    result = services.backfill_launches(
        [past("A")], providers=[FakeProvider(errors=[ProviderError()])]
    )
    assert result.errors == 1 and result.written == 0


def test_backfill_now_sets_fetched_at():
    services.backfill_launch(past("A"), providers=[FakeProvider()], now=NOW)
    assert row("A", S.LIFTOFF).fetched_at == NOW


def test_backfill_falls_through_after_not_supported():
    nope, ok = FakeProvider("nope", archive=False), FakeProvider("ok")
    result = services.backfill_launch(past("A"), providers=[nope, ok])
    assert result.written == 1 and row("A", S.LIFTOFF).provider == "ok"


# -- read helpers ------------------------------------------------------------


def test_best_snapshots_prefers_liftoff_then_now_then_forecast(django_assert_num_queries):
    make_row("A", S.FORECAST, temperature_c=1)
    make_row("A", S.NOW, temperature_c=2)
    make_row("A", S.LIFTOFF, temperature_c=3)
    make_row("B", S.FORECAST, temperature_c=4)
    make_row("B", S.NOW, temperature_c=5)
    make_row("C", S.FORECAST, temperature_c=6)

    with django_assert_num_queries(1):
        best = services.best_snapshots(["A", "B", "C", "D"])
    assert {k: v.temperature_c for k, v in best.items()} == {"A": 3, "B": 5, "C": 6}
    assert services.best_snapshot("C").temperature_c == 6
    assert services.best_snapshot("D") is None


# -- cleanup and credit ------------------------------------------------------


def test_cleanup_orphans_deletes_rows_of_unknown_launches():
    for key in ("A", "B", "C"):
        make_row(key, S.FORECAST)
        make_row(key, S.NOW)
    assert services.cleanup_orphans(iter(["A", "C"])) == 2
    assert set(LaunchWeather.objects.values_list("launch_key", flat=True)) == {"A", "C"}
    assert services.cleanup_orphans(["A", "C"]) == 0


def test_cleanup_refuses_an_empty_key_list():
    make_row("A", S.FORECAST)
    with pytest.raises(ValueError):
        services.cleanup_orphans([])
    assert LaunchWeather.objects.count() == 1
    assert services.cleanup_orphans([], allow_empty=True) == 1


def test_credit():
    c = services.credit("open_meteo")
    assert (c.text, c.url) == ("Weather: Open-Meteo", "https://open-meteo.com/")
    assert services.credit(OpenMeteoProvider()) == c
    with pytest.raises(ValueError):
        services.credit("nope")


def test_load_providers_reads_the_setting(settings):
    assert [p.name for p in services.load_providers()] == ["open_meteo"]
    settings.LAUNCH_WEATHER = {"PROVIDERS": ["nope"]}
    with pytest.raises(ValueError):
        services.load_providers()
