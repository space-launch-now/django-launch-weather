"""Provider registry: build the configured providers and look up their credit text."""

from __future__ import annotations

from . import conf
from .providers import Credit, OpenMeteoProvider, WeatherProvider

PROVIDER_CLASSES = {OpenMeteoProvider.name: OpenMeteoProvider}


def load_providers() -> list[WeatherProvider]:
    """Build the providers named in PROVIDERS, in order."""
    out = []
    for name in conf.get("PROVIDERS"):
        try:
            out.append(PROVIDER_CLASSES[name]())
        except KeyError:
            raise ValueError(f"Unknown provider in PROVIDERS: {name}") from None
    return out


def credit(provider: str | WeatherProvider) -> Credit:
    """The credit text and link to show next to a provider's data."""
    if isinstance(provider, str):
        try:
            return PROVIDER_CLASSES[provider].credit
        except KeyError:
            raise ValueError(f"Unknown weather provider: {provider}") from None
    return provider.credit
