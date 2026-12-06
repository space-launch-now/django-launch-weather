"""The one place that reads the LAUNCH_WEATHER settings dict."""

from __future__ import annotations

from typing import Any

from django.conf import settings

DEFAULTS: dict[str, Any] = {
    "PROVIDERS": ["open_meteo"],
    "OPEN_METEO_API_KEY": "",
    # Empty means: pick the free host, or the customer host when a key is set.
    "OPEN_METEO_BASE_URL": "",
    "BATCH_SIZE": 20,
    "HORIZON_DAYS": 16,
    # Seconds between refreshes, by distance to NET (plan section 7).
    "CADENCE": {
        "within_24h": 30 * 60,
        "within_7d": 3 * 60 * 60,
        "within_horizon": 6 * 60 * 60,
        "in_progress": 15 * 60,
    },
    "HOURLY_BEFORE": 6,
    "HOURLY_AFTER": 6,
    # UNVERIFIED: the Open-Meteo docs name these datasets but not their API values.
    "ARCHIVE_IFS_MODEL": "ecmwf_ifs",
    "ARCHIVE_ERA5_LAND_MODEL": "era5_land",
    "REQUEST_TIMEOUT": 30,
}


def get(name: str) -> Any:
    """Return one setting: the host's value if given, else the default."""
    if name not in DEFAULTS:
        raise KeyError(f"Unknown LAUNCH_WEATHER setting: {name}")
    user = getattr(settings, "LAUNCH_WEATHER", None) or {}
    if name in user:
        return user[name]
    return DEFAULTS[name]
