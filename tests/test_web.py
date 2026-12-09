"""The API over HTTP and the WebSocket, in-process through Starlette's test client."""

from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient, WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from qoqpit.kernel.api.events import QUEUE
from qoqpit.kernel.api.table import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    NEEDS_WEBSOCKET,
    PARSE_ERROR,
)
from qoqpit.kernel.api.web import PAGE_POLICY, create_app
from qoqpit.kernel.core import Kernel

PORT = 7800
OWN_PAGE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(Kernel(), PORT)) as client:
        yield client


def request(method: str, params: dict[str, Any] | None = None, id: int = 1) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}


def test_kernel_info_is_the_same_over_http_and_the_websocket(client: TestClient) -> None:
    over_http = client.post("/api/v1", json=request("kernel.info")).json()
    with client.websocket_connect("/api/v1/ws") as websocket:
        websocket.send_json(request("kernel.info"))
        over_websocket = websocket.receive_json()

    assert over_http == over_websocket
    assert over_http["result"]["name"] == "qoqpit"


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (request("kernel.nothing"), METHOD_NOT_FOUND),
        (request("kernel.ping", {"message": ["not", "text"]}), INVALID_PARAMS),
        ({"jsonrpc": "2.0", "id": 1, "method": "kernel.info", "params": [1]}, INVALID_PARAMS),
        ({"jsonrpc": "1.0", "id": 1, "method": "kernel.info"}, INVALID_REQUEST),
        ([], INVALID_REQUEST),
    ],
)
def test_errors_are_the_ones_defined_for_them(client: TestClient, body: Any, code: int) -> None:
    for answer in (http_answer(client, body), websocket_answer(client, body)):
        assert answer["error"]["code"] == code
        assert "result" not in answer


def test_events_need_the_websocket(client: TestClient) -> None:
    answer = http_answer(client, request("kernel.subscribe", {"topics": ["kernel.ping"]}))

    assert answer["error"]["code"] == NEEDS_WEBSOCKET


def http_answer(client: TestClient, body: Any) -> Any:
    return client.post("/api/v1", json=body).json()


def websocket_answer(client: TestClient, body: Any) -> Any:
    with client.websocket_connect("/api/v1/ws") as websocket:
        websocket.send_json(body)
        return websocket.receive_json()


def test_text_that_is_not_json_is_a_parse_error(client: TestClient) -> None:
    answer = client.post("/api/v1", content=b"{not json").json()

    assert answer == {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": PARSE_ERROR, "message": "Parse error"},
    }
    with client.websocket_connect("/api/v1/ws") as websocket:
        websocket.send_bytes(b"{not json")
        assert websocket.receive_json() == answer


def test_a_batch_answers_each_request_and_no_notification(client: TestClient) -> None:
    notification = {"jsonrpc": "2.0", "method": "kernel.info"}
    answers = client.post(
        "/api/v1",
        json=[
            request("kernel.info", id=1),
            notification,
            request("kernel.nothing", id=2),
        ],
    ).json()

    assert [answer["id"] for answer in answers] == [1, 2]
    assert client.post("/api/v1", json=notification).status_code == 204


def events(websocket: Any, count: int) -> list[tuple[int, str]]:
    received = [websocket.receive_json() for _ in range(count)]
    assert all(message["method"] == "kernel.event" for message in received)
    return [(m["params"]["sequence"], m["params"]["payload"]["message"]) for m in received]


def ping(client: TestClient, message: str) -> None:
    assert (
        "result" in client.post("/api/v1", json=request("kernel.ping", {"message": message})).json()
    )


def subscribed(websocket: WebSocketTestSession) -> tuple[int, bool]:
    result = websocket.receive_json()["result"]
    assert result.keys() == {"sequence", "reload", "run"}
    return result["sequence"], result["reload"]


def test_a_subscriber_receives_events_in_order_and_after_a_reconnect_exactly_the_missed_ones(
    client: TestClient,
) -> None:
    with client.websocket_connect("/api/v1/ws") as websocket:
        websocket.send_json(request("kernel.subscribe", {"topics": ["kernel.ping"]}))
        assert subscribed(websocket) == (0, False)
        for message in ("one", "two", "three"):
            ping(client, message)
        assert events(websocket, 3) == [(1, "one"), (2, "two"), (3, "three")]

    ping(client, "four")
    ping(client, "five")

    with client.websocket_connect("/api/v1/ws") as websocket:
        websocket.send_json(request("kernel.subscribe", {"topics": ["kernel.ping"], "after": 3}))
        assert events(websocket, 2) == [(4, "four"), (5, "five")]
        assert subscribed(websocket) == (5, False)
        ping(client, "six")
        assert events(websocket, 1) == [(6, "six")]


def test_a_reconnecting_client_gets_a_replay_longer_than_its_queue(client: TestClient) -> None:
    count = QUEUE + 44
    for number in range(count):
        ping(client, str(number))
    with client.websocket_connect("/api/v1/ws") as websocket:
        websocket.send_json(request("kernel.subscribe", {"topics": ["kernel.ping"], "after": 0}))
        assert events(websocket, count) == [(n + 1, str(n)) for n in range(count)]
        assert subscribed(websocket) == (count, False)
        ping(client, "next")
        assert events(websocket, 1) == [(count + 1, "next")]


def test_a_client_whose_events_are_gone_is_told_to_reload() -> None:
    kernel = Kernel()
    kernel.events.history_limits = (2, kernel.events.history_limits[1])
    with TestClient(create_app(kernel, PORT)) as client:
        for message in ("one", "two", "three"):
            ping(client, message)
        with client.websocket_connect("/api/v1/ws") as websocket:
            websocket.send_json(
                request("kernel.subscribe", {"topics": ["kernel.ping"], "after": 0})
            )
            assert subscribed(websocket) == (3, True)
            websocket.send_json(
                request("kernel.subscribe", {"topics": ["kernel.ping"], "after": 9})
            )
            assert subscribed(websocket) == (3, True)


def test_a_client_of_an_earlier_run_of_the_kernel_is_told_to_reload() -> None:
    earlier, later = Kernel(), Kernel()
    with TestClient(create_app(earlier, PORT)) as client:
        ping(client, "before the restart")
        with client.websocket_connect("/api/v1/ws") as websocket:
            websocket.send_json(request("kernel.subscribe", {"topics": ["kernel.ping"]}))
            run = websocket.receive_json()["result"]["run"]
    with TestClient(create_app(later, PORT)) as client:
        for message in ("one", "two", "three"):
            ping(client, message)
        with client.websocket_connect("/api/v1/ws") as websocket:
            params = {"topics": ["kernel.ping"], "after": 1, "run": run}
            websocket.send_json(request("kernel.subscribe", params))
            assert websocket.receive_json()["result"] == {
                "sequence": 3,
                "reload": True,
                "run": later.events.run,
            }
            params["run"] = later.events.run
            websocket.send_json(request("kernel.subscribe", params))
            assert events(websocket, 2) == [(2, "two"), (3, "three")]
            assert subscribed(websocket) == (3, False)

    assert run == earlier.events.run != later.events.run


def test_the_page_is_served_with_a_policy_that_keeps_it_to_its_files_and_the_api(
    client: TestClient,
) -> None:
    page = client.get("/")
    script = client.get("/app.js")

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert '<script type="module" src="app.js">' in page.text
    assert script.headers["content-type"].startswith("text/javascript")
    for response in (page, script):
        assert response.headers["content-security-policy"] == PAGE_POLICY
        assert response.headers["cache-control"] == "no-cache"


def test_the_page_can_be_kept_on_a_home_screen_as_an_app_with_its_name_and_icons(
    client: TestClient,
) -> None:
    page = client.get("/").text
    manifest = client.get("/manifest.webmanifest")
    worker = client.get("/notice-worker.js")

    assert '<link rel="manifest" href="manifest.webmanifest">' in page
    assert '<link rel="apple-touch-icon" href="app-icon-180.png">' in page
    assert manifest.headers["content-type"] == "application/manifest+json"
    assert manifest.headers["content-security-policy"] == PAGE_POLICY
    assert "manifest-src 'self'" in PAGE_POLICY
    assert "worker-src 'self'" in PAGE_POLICY
    assert "media-src 'self' blob: data:" in PAGE_POLICY
    assert "https://api.groq.com" in PAGE_POLICY
    described = manifest.json()
    assert (described["name"], described["display"], described["start_url"]) == (
        "Qoqpit",
        "standalone",
        "./",
    )
    assert {icon["purpose"] for icon in described["icons"]} == {"any", "maskable"}
    for icon in [*described["icons"], {"src": "app-icon-180.png", "type": "image/png"}]:
        served = client.get(f"/{icon['src']}")
        assert served.status_code == 200
        assert served.headers["content-type"] == icon["type"]
    assert worker.headers["content-type"].startswith("text/javascript")


@pytest.mark.parametrize("path", ["/__init__.py", "/nothing.js", "/api/v2", "/__pycache__/"])
def test_only_the_page_files_are_served(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


def test_the_api_takes_no_get(client: TestClient) -> None:
    assert client.get("/api/v1").status_code == 404


def test_an_unknown_topic_is_invalid_params(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as websocket:
        websocket.send_json(request("kernel.subscribe", {"topics": ["kernel.nothing"]}))
        assert websocket.receive_json()["error"]["code"] == INVALID_PARAMS


@pytest.mark.parametrize("origin", ["https://example.com", "http://localhost:9999", "null"])
def test_a_foreign_origin_is_refused(client: TestClient, origin: str) -> None:
    answer = client.post("/api/v1", json=request("kernel.info"), headers={"Origin": origin})
    assert answer.status_code == 403
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        client.websocket_connect("/api/v1/ws", headers={"Origin": origin}),
    ):
        pass
    assert refused.value.code == 1008


@pytest.mark.parametrize(
    "headers", [{"Origin": OWN_PAGE}, {"Origin": f"http://localhost:{PORT}"}, {}]
)
def test_the_own_page_and_programs_are_let_in(client: TestClient, headers: dict[str, str]) -> None:
    assert client.post("/api/v1", json=request("kernel.info"), headers=headers).status_code == 200
    with client.websocket_connect("/api/v1/ws", headers=headers) as websocket:
        websocket.send_json(request("kernel.info"))
        assert "result" in websocket.receive_json()


def test_only_the_configured_https_origin_is_added_to_the_browser_allowlist() -> None:
    origin = "https://preview.example.test:8443"
    forwarded = {
        "Forwarded": "host=preview.example.test:8443;proto=https",
        "X-Forwarded-Host": "preview.example.test:8443",
        "X-Forwarded-Proto": "https",
    }
    body = request("kernel.info")
    with TestClient(create_app(Kernel(), PORT, browser_origin=origin)) as client:
        headers = {"Origin": origin}
        answer = client.post("/api/v1", json=body, headers=headers)
        assert answer.json()["result"]["name"] == "qoqpit"
        with client.websocket_connect("/api/v1/ws", headers=headers) as websocket:
            websocket.send_json(body)
            assert websocket.receive_json()["result"]["name"] == "qoqpit"

        for foreign in ("http://preview.example.test:8443", "https://preview.example.test"):
            headers = forwarded | {"Origin": foreign}
            assert client.post("/api/v1", json=body, headers=headers).status_code == 403
            with (
                pytest.raises(WebSocketDisconnect) as refused,
                client.websocket_connect("/api/v1/ws", headers=headers),
            ):
                pass
            assert refused.value.code == 1008
