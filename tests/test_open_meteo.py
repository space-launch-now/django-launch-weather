from datetime import UTC, date, datetime

import pytest
import requests

from launch_weather.providers import (
    OpenMeteoProvider,
    OutOfCoverage,
    Point,
    ProviderError,
    RateLimited,
    Reading,
)
from tests.stub import load

A = Point("pad-a", 28.5619, -80.5773)  # Cape Canaveral SLC-40
B = Point("pad-b", 5.239, -52.768)  # Kourou ELA-3


def provider(stub, **kw):
    session, adapter = stub
    return OpenMeteoProvider(session, **kw), adapter


def test_credit_and_covers(stub):
    p, _ = provider(stub)
    assert p.credit.text == "Weather: Open-Meteo"
    assert p.credit.url == "https://open-meteo.com/"
    assert p.covers(A) and p.covers(Point("x", -89.0, 0.0))


def test_forecast_batches_pads_and_maps(stub):
    p, adapter = provider(stub)
    adapter.queue(load("forecast_two_pads"))
    start = datetime(2026, 12, 8, 1, tzinfo=UTC)
    end = datetime(2026, 12, 8, 4, tzinfo=UTC)
    out = p.forecast([A, B], start, end)

    q = adapter.query()
    assert adapter.host() == "api.open-meteo.com"
    assert adapter.path() == "/v1/forecast"
    assert q["latitude"] == "28.5619,5.239"
    assert q["longitude"] == "-80.5773,-52.768"
    assert q["wind_speed_unit"] == "ms"
    assert q["temperature_unit"] == "celsius"
    assert q["timezone"] == "GMT"
    assert "models" not in q and "apikey" not in q
    assert "precipitation_probability" in q["hourly"]
    assert q["start_date"] == "2026-12-08" and q["end_date"] == "2026-12-08"

    assert set(out) == {"pad-a", "pad-b"}
    assert [r.valid_time.hour for r in out["pad-a"]] == [1, 2, 3, 4]
    r = out["pad-a"][0]
    assert isinstance(r, Reading)
    assert r.valid_time.tzinfo is UTC
    assert r.wind_speed_ms == 2.3
    assert r.wind_gust_ms == 5.4
    assert r.wind_direction_deg == 225
    assert r.cloud_low_pct == 47 and r.cloud_mid_pct == 0 and r.cloud_high_pct == 6
    assert r.precip_probability_pct == 2
    assert r.weather_code == 1 and isinstance(r.weather_code, int)
    assert r.model_name == "best_match"
    assert out["pad-b"][0].weather_code == 55


def test_forecast_single_pad_object_reply(stub):
    p, adapter = provider(stub)
    adapter.queue(load("forecast_one_pad"))
    out = p.forecast([A], datetime(2026, 12, 8, tzinfo=UTC), datetime(2026, 12, 8, 5, tzinfo=UTC))
    assert len(out["pad-a"]) == 6


def test_current(stub):
    p, adapter = provider(stub)
    adapter.queue(load("current_two_pads"))
    out = p.current([A, B])
    assert "current" in adapter.query()
    assert "hourly" not in adapter.query()
    assert out["pad-a"].temperature_c == 23.6
    assert out["pad-a"].valid_time == datetime(2026, 12, 7, 13, 45, tzinfo=UTC)
    assert out["pad-b"].wind_direction_deg == 78


def test_archive_ifs_from_2017(stub):
    p, adapter = provider(stub)
    adapter.queue(load("archive_ifs"))
    out = p.archive(A, date(2024, 3, 10), date(2024, 3, 10))
    assert adapter.host() == "archive-api.open-meteo.com"
    assert adapter.path() == "/v1/archive"
    q = adapter.query()
    assert q["models"] == "ecmwf_ifs"
    assert q["start_date"] == "2024-03-10"
    assert "precipitation_probability" not in q["hourly"]
    assert len(out) == 24
    assert out[0].wind_gust_ms == 8.5
    assert out[0].precip_probability_pct is None
    assert out[0].model_name == "ecmwf_ifs"


def test_archive_before_2017_uses_era5_seamless_and_fills_every_variable(stub):
    p, adapter = provider(stub)
    adapter.queue(load("archive_era5_seamless"))
    out = p.archive(A, date(2010, 6, 1), date(2010, 6, 1))
    assert adapter.host() == "archive-api.open-meteo.com"
    assert adapter.query()["models"] == "era5_seamless"
    assert len(out) == 24
    r = out[0]
    assert r.model_name == "era5_seamless"
    for field in (
        "temperature_c wind_speed_ms wind_gust_ms wind_direction_deg cloud_cover_pct "
        "cloud_low_pct cloud_mid_pct cloud_high_pct weather_code"
    ).split():
        assert getattr(r, field) is not None, field
    assert r.precip_probability_pct is None


def test_archive_1961_pad_day_has_data(stub):
    p, adapter = provider(stub)
    adapter.queue(load("archive_era5_seamless_1961"))
    out = p.archive(Point("baikonur", 45.92, 63.342), date(1961, 4, 12), date(1961, 4, 12))
    assert adapter.query()["start_date"] == "1961-04-12"
    assert len(out) == 24 and out[0].wind_gust_ms == 3.6 and out[0].weather_code == 0


def test_archive_era5_land_model_setting_parses_all_null_reply(stub, settings):
    settings.LAUNCH_WEATHER = {"ARCHIVE_ERA5_MODEL": "era5_land"}
    p, adapter = provider(stub)
    adapter.queue(load("archive_era5_land"))
    out = p.archive(A, date(2010, 6, 1), date(2010, 6, 1))
    assert adapter.query()["models"] == "era5_land"
    # Recorded: ERA5-Land returns temperature only at this coastal pad.
    assert out[0].temperature_c == 26.4
    assert out[0].wind_speed_ms is None and out[0].wind_gust_ms is None
    assert out[0].cloud_cover_pct is None and out[0].weather_code is None
    assert out[0].model_name == "era5_land"


def test_archive_range_across_2017_makes_two_calls(stub):
    p, adapter = provider(stub)
    adapter.queue(load("archive_era5_seamless"))
    adapter.queue(load("archive_ifs"))
    out = p.archive(A, date(2016, 12, 31), date(2017, 1, 2))
    assert [adapter.query(i)["models"] for i in (0, 1)] == ["era5_seamless", "ecmwf_ifs"]
    assert adapter.query(0)["end_date"] == "2016-12-31"
    assert adapter.query(1)["start_date"] == "2017-01-01"
    assert len(out) == 48


def test_api_key_uses_customer_host(stub):
    p, adapter = provider(stub, api_key="test-key")
    adapter.queue(load("current_two_pads"))
    p.current([A, B])
    assert adapter.host() == "customer-api.open-meteo.com"
    assert adapter.query()["apikey"] == "test-key"
    adapter.queue(load("archive_ifs"))
    p.archive(A, date(2024, 3, 10), date(2024, 3, 10))
    assert adapter.host() == "customer-archive-api.open-meteo.com"
    assert adapter.query()["apikey"] == "test-key"


def test_key_from_settings(stub, settings):
    settings.LAUNCH_WEATHER = {"OPEN_METEO_API_KEY": "from-settings"}
    p, adapter = provider(stub)
    adapter.queue(load("forecast_one_pad"))
    p.forecast([A], datetime(2026, 12, 8, tzinfo=UTC), datetime(2026, 12, 8, 5, tzinfo=UTC))
    assert adapter.query()["apikey"] == "from-settings"


def test_base_url_setting(stub):
    p, adapter = provider(stub, base_url="https://example.test/")
    adapter.queue(load("forecast_one_pad"))
    p.forecast([A], datetime(2026, 12, 8, tzinfo=UTC), datetime(2026, 12, 8, 5, tzinfo=UTC))
    assert adapter.host() == "example.test"
    assert adapter.path() == "/v1/forecast"


def test_429_raises_rate_limited_with_retry_after(stub):
    p, adapter = provider(stub)
    adapter.queue({"error": True, "reason": "slow down"}, 429, {"Retry-After": "12"})
    with pytest.raises(RateLimited) as info:
        p.current([A])
    assert info.value.retry_after == 12.0


def test_429_without_header(stub):
    p, adapter = provider(stub)
    adapter.queue({}, 429)
    with pytest.raises(RateLimited) as info:
        p.current([A])
    assert info.value.retry_after is None


def test_400_raises_provider_error_with_reason(stub):
    p, adapter = provider(stub)
    adapter.queue(load("error_bad_variable"), 400)
    with pytest.raises(ProviderError, match="Cannot initialize") as info:
        p.current([A])
    assert not isinstance(info.value, RateLimited)


def test_400_out_of_range_date_carries_the_reason(stub):
    p, adapter = provider(stub)
    adapter.queue(load("error_out_of_range"), 400)
    with pytest.raises(ProviderError, match="out of allowed range") as info:
        p.forecast([A], datetime(2027, 12, 8, tzinfo=UTC), datetime(2027, 12, 9, tzinfo=UTC))
    assert not isinstance(info.value, RateLimited)


def test_500_and_bad_json(stub):
    p, adapter = provider(stub)
    adapter.queue(b"oops", 500)
    with pytest.raises(ProviderError):
        p.current([A])
    adapter.queue(b"not json", 200)
    with pytest.raises(ProviderError):
        p.current([A])


def test_wrong_location_count(stub):
    p, adapter = provider(stub)
    adapter.queue(load("forecast_one_pad"))
    with pytest.raises(ProviderError):
        p.forecast([A, B], datetime(2026, 12, 8, tzinfo=UTC), datetime(2026, 12, 8, 5, tzinfo=UTC))


def test_transport_failure_is_provider_error():
    class Boom(requests.adapters.HTTPAdapter):
        def send(self, request, **kwargs):
            raise requests.ConnectionError("down")

    session = requests.Session()
    session.mount("https://", Boom())
    with pytest.raises(ProviderError):
        OpenMeteoProvider(session).current([A])


def test_error_types():
    assert issubclass(OutOfCoverage, ProviderError)


def test_no_request_outside_stub(stub):
    # An unstubbed call (no queued reply) fails loudly; so does a plain session.
    p, _ = provider(stub)
    with pytest.raises(AssertionError):
        p.current([A])
    with pytest.raises(AssertionError, match="outside the stub"):
        OpenMeteoProvider(requests.Session()).current([A])
