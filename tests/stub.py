"""A stub requests adapter that serves fixtures and records every request."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from requests.adapters import HTTPAdapter

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class StubAdapter(HTTPAdapter):
    """Serve canned replies. A request with no queued reply fails the test."""

    def __init__(self):
        super().__init__()
        self.replies: list[tuple[int, object, dict]] = []
        self.requests: list[requests.PreparedRequest] = []

    def queue(self, body, status: int = 200, headers: dict | None = None):
        self.replies.append((status, body, headers or {}))

    def send(self, request, **kwargs):
        self.requests.append(request)
        if not self.replies:
            raise AssertionError(f"Unexpected request: {request.url}")
        status, body, headers = self.replies.pop(0)
        response = requests.Response()
        response.status_code = status
        response.url = request.url
        response.headers.update(headers)
        response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
        response.request = request
        return response

    def query(self, index: int = -1) -> dict[str, str]:
        parsed = parse_qs(urlsplit(self.requests[index].url).query)
        return {k: v[0] for k, v in parsed.items()}

    def host(self, index: int = -1) -> str:
        return urlsplit(self.requests[index].url).netloc

    def path(self, index: int = -1) -> str:
        return urlsplit(self.requests[index].url).path


def make_session() -> tuple[requests.Session, StubAdapter]:
    """Both schemes go to the stub, so no request can leave the process."""
    session = requests.Session()
    adapter = StubAdapter()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session, adapter
