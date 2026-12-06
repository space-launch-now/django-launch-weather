from launch_weather import conf


def test_defaults():
    assert conf.get("PROVIDERS") == ["open_meteo"]
    assert conf.get("BATCH_SIZE") == 20
    assert conf.get("HORIZON_DAYS") == 16
    assert conf.get("HOURLY_BEFORE") == 6
    assert conf.get("HOURLY_AFTER") == 6
    assert conf.get("CADENCE")["within_24h"] == 1800
    assert conf.get("OPEN_METEO_API_KEY") == ""


def test_override(settings):
    settings.LAUNCH_WEATHER = {"BATCH_SIZE": 5}
    assert conf.get("BATCH_SIZE") == 5
    assert conf.get("HORIZON_DAYS") == 16


def test_unknown_name():
    import pytest

    with pytest.raises(KeyError):
        conf.get("NOPE")
