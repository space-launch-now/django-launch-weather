"""One provider call, and the walk over providers in order, shared by the service steps."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from .providers import Point, ProviderError, WeatherProvider


def ask[T](
    provider: WeatherProvider,
    call: Callable[[WeatherProvider], T],
    on_request: Callable[[], None],
    on_error: Callable[[ProviderError], None],
) -> T | None:
    """Count one request and call the provider. Returns None after a provider error."""
    on_request()
    try:
        return call(provider)
    except ProviderError as exc:
        on_error(exc)
        return None


def first_answer[T](
    providers: Iterable[WeatherProvider],
    point: Point,
    call: Callable[[WeatherProvider], T | None],
    on_request: Callable[[], None],
    on_error: Callable[[ProviderError], None],
) -> tuple[WeatherProvider, T] | None:
    """The first provider that covers `point` and gives an answer that is not None.

    A provider that does not cover the point is skipped without a request. After an error, or
    when `call` returns None, the next provider is tried.
    """
    for provider in providers:
        if not provider.covers(point):
            continue
        answer = ask(provider, call, on_request, on_error)
        if answer is not None:
            return provider, answer
    return None
