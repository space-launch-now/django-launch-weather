"""Bare Django settings for the test run."""

SECRET_KEY = "test-only"  # noqa: S105
DEBUG = False
USE_TZ = True
INSTALLED_APPS = ["launch_weather"]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
