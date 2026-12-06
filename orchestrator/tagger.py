"""The tagging call, the one expensive call the activity makes, and the client it goes through.

A test user's creative goes to MockTaggerClient, which answers from mock_results.json and
never leaves the process. Every other creative goes to HttpTaggerClient, which posts to
TAGGER_URL.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from http import HTTPStatus
from pathlib import Path
from typing import Protocol

from orchestrator.models.tag_request import TagRequest
from orchestrator.models.tag_result import TagResult

# A creative with exactly this name makes the mock client refuse the request, so the error
# path can be exercised end to end.
FAIL_TAGGING_USER_REQUEST_ERROR = "FAIL_TAGGING_USER_REQUEST_ERROR"

MOCK_RESULTS = Path(__file__).with_name("mock_results.json")

# The 4xx answers that ask the caller to try again. They are not refusals: they take the same
# bare raise a 5xx answer does, so Temporal retries the call. Every other 4xx is a refusal.
RETRYABLE_4XX = frozenset({HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS})


class TaggingRejected(Exception):
    """The tagging service refused the request: retrying cannot help."""


class TaggerClient(Protocol):
    async def tag(self, request: TagRequest) -> TagResult: ...


class MockTaggerClient:
    """Canned answers: the first rule whose `contains` is in the name, else the default."""

    def __init__(self, results_path: Path = MOCK_RESULTS) -> None:
        data = json.loads(Path(results_path).read_text())
        self._rules = data["rules"]
        self._default = data["default"]

    async def tag(self, request: TagRequest) -> TagResult:
        if request.name == FAIL_TAGGING_USER_REQUEST_ERROR:
            raise TaggingRejected("mock tagger: user request error")
        name = request.name.lower()
        for rule in self._rules:
            if rule["contains"] in name:
                return TagResult.model_validate(rule["result"])
        return TagResult.model_validate(self._default)


class HttpTaggerClient:
    """Posts the request as JSON to `<url>/tag` and reads a TagResult back."""

    def __init__(self, url: str, timeout: float = 10.0) -> None:
        self.url = url
        self.timeout = timeout

    async def tag(self, request: TagRequest) -> TagResult:
        if not self.url:
            raise TaggingRejected("TAGGER_URL is not set")
        raw = await asyncio.to_thread(self._post, request.model_dump_json().encode())
        return TagResult.model_validate_json(raw)

    def _post(self, body: bytes) -> bytes:
        req = urllib.request.Request(
            self.url.rstrip("/") + "/tag",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500 and e.code not in RETRYABLE_4XX:
                raise TaggingRejected(
                    f"tagging service refused the request: HTTP {e.code}"
                ) from e
            raise


def client_for(is_test_user: bool, tagger_url: str) -> TaggerClient:
    """The client for one creative: the mock for a test user's, the real service otherwise."""
    if is_test_user:
        return MockTaggerClient()
    return HttpTaggerClient(tagger_url)
