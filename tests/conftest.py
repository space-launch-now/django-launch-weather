import pytest
import requests

from tests.stub import make_session


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail any request that skips the stub adapter."""

    def refuse(self, request, **kwargs):
        raise AssertionError(f"Request outside the stub: {request.url}")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", refuse)


@pytest.fixture
def stub():
    # make_session mounts StubAdapter, which overrides send, so the patch above
    # only catches sessions that do not use the stub.
    return make_session()
