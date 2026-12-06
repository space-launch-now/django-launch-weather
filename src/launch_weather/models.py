from django.db import models


class LaunchWeather(models.Model):
    class State(models.TextChoices):
        FORECAST = "forecast", "Forecast"
        NOW = "now", "Now"
        LIFTOFF = "liftoff", "Liftoff"

    class Source(models.TextChoices):
        MODEL = "model", "Model"
        ARCHIVE = "archive", "Archive"

    launch_key = models.CharField(max_length=64)
    state = models.CharField(max_length=16, choices=State.choices)
    valid_time = models.DateTimeField()
    fetched_at = models.DateTimeField()
    latitude = models.FloatField()
    longitude = models.FloatField()
    temperature_c = models.FloatField(null=True, blank=True)
    wind_speed_ms = models.FloatField(null=True, blank=True)
    wind_gust_ms = models.FloatField(null=True, blank=True)
    wind_direction_deg = models.FloatField(null=True, blank=True)
    cloud_cover_pct = models.FloatField(null=True, blank=True)
    cloud_low_pct = models.FloatField(null=True, blank=True)
    cloud_mid_pct = models.FloatField(null=True, blank=True)
    cloud_high_pct = models.FloatField(null=True, blank=True)
    precip_probability_pct = models.FloatField(null=True, blank=True)
    weather_code = models.SmallIntegerField(null=True, blank=True)
    source = models.CharField(max_length=16, choices=Source.choices)
    provider = models.CharField(max_length=20)
    model_name = models.CharField(max_length=40)
    hourly = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["launch_key", "state"], name="launch_weather_unique_launch_state"
            ),
        ]
        indexes = [
            models.Index(fields=["state", "fetched_at"], name="lw_state_fetched_idx"),
            models.Index(fields=["launch_key"], name="lw_launch_key_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.launch_key} {self.state} {self.valid_time:%Y-%m-%d %H:%M}"
