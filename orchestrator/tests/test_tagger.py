import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from orchestrator.models.tag_request import TagRequest
from orchestrator.tagger import (
    FAIL_TAGGING_USER_REQUEST_ERROR,
    HttpTaggerClient,
    MockTaggerClient,
    TaggingRejected,
    client_for,
)

CREATIVE_ID = "00000000-0000-4000-8000-000000000001"


def request(name: str) -> TagRequest:
    return TagRequest(creative_id=CREATIVE_ID, name=name)


async def test_mock_gives_the_canned_result():
    result = await MockTaggerClient().tag(request("Spring launch banner"))
    assert (result.tag, result.confidence) == ("display-banner", 0.92)


async def test_mock_falls_back_to_the_default():
    result = await MockTaggerClient().tag(request("Plain text ad"))
    assert result.tag == "general"


async def test_magic_name_raises_a_user_request_error():
    with pytest.raises(TaggingRejected, match="user request error"):
        await MockTaggerClient().tag(request(FAIL_TAGGING_USER_REQUEST_ERROR))


def test_a_test_user_gets_the_mock_client():
    assert isinstance(client_for(True, "https://tagger.invalid"), MockTaggerClient)


def test_a_real_user_gets_the_http_client():
    client = client_for(False, "https://tagger.invalid")
    assert isinstance(client, HttpTaggerClient)
    assert client.url == "https://tagger.invalid"


async def test_http_client_without_url_refuses():
    with pytest.raises(TaggingRejected, match="TAGGER_URL"):
        await HttpTaggerClient("").tag(request("x"))


@pytest.fixture
def tagging_service():
    """A stand-in tagging service on 127.0.0.1; `status` sets its next answer's code."""
    seen = []
    state = {"status": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(
                (
                    self.path,
                    json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                )
            )
            body = json.dumps({"tag": "from-http", "confidence": 0.7}).encode()
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", seen, state
    server.shutdown()
    server.server_close()


async def test_http_client_posts_the_request(tagging_service):
    url, seen, _ = tagging_service
    result = await HttpTaggerClient(url).tag(request("Spring launch banner"))
    assert result.tag == "from-http"
    assert seen == [
        ("/tag", {"creative_id": CREATIVE_ID, "name": "Spring launch banner"})
    ]


@pytest.mark.parametrize("status", [400, 404, 422])
async def test_http_client_other_4xx_is_not_retryable(tagging_service, status):
    url, _, state = tagging_service
    state["status"] = status
    with pytest.raises(TaggingRejected, match=f"HTTP {status}"):
        await HttpTaggerClient(url).tag(request("x"))


@pytest.mark.parametrize("status", [408, 429, 503])
async def test_http_client_408_429_and_5xx_are_retryable(tagging_service, status):
    url, _, state = tagging_service
    state["status"] = status
    with pytest.raises(Exception) as excinfo:
        await HttpTaggerClient(url).tag(request("x"))
    assert not isinstance(excinfo.value, TaggingRejected)
    assert isinstance(excinfo.value, urllib.error.HTTPError)
    assert excinfo.value.code == status
