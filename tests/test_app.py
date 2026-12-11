import json
import logging
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator

import pytest

from taskflow.app import make_server


@pytest.fixture
def base_url() -> Iterator[str]:
    server = make_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def get(url: str) -> tuple[int, str, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: S310 (local test server)
            return resp.status, resp.headers["Content-Type"], resp.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.headers["Content-Type"], err.read().decode()


def test_health_ok_by_default(base_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TASKFLOW_FORCE_UNHEALTHY", raising=False)
    monkeypatch.delenv("TASKFLOW_BUILD_UNHEALTHY", raising=False)
    monkeypatch.setenv("APP_VERSION", "1.2.3")
    status, ctype, body = get(f"{base_url}/health")
    assert status == 200
    assert ctype == "application/json"
    assert json.loads(body) == {"status": "ok", "version": "1.2.3"}


@pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", "on"])
def test_health_forced_unhealthy_returns_503(
    base_url: str, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.delenv("TASKFLOW_BUILD_UNHEALTHY", raising=False)
    monkeypatch.setenv("TASKFLOW_FORCE_UNHEALTHY", value)
    status, _, body = get(f"{base_url}/health")
    assert status == 503
    assert json.loads(body)["status"] == "unhealthy"


@pytest.mark.parametrize("value", ["", "false", "0", "no"])
def test_health_flag_off_values_stay_healthy(
    base_url: str, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.delenv("TASKFLOW_BUILD_UNHEALTHY", raising=False)
    monkeypatch.setenv("TASKFLOW_FORCE_UNHEALTHY", value)
    status, _, _ = get(f"{base_url}/health")
    assert status == 200


@pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", "on"])
def test_health_build_unhealthy_returns_503_even_if_host_flag_is_false(
    base_url: str, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("TASKFLOW_BUILD_UNHEALTHY", value)
    monkeypatch.setenv("TASKFLOW_FORCE_UNHEALTHY", "false")
    monkeypatch.setenv("APP_VERSION", "1.2.3-unhealthy")
    status, _, body = get(f"{base_url}/health")
    assert status == 503
    assert json.loads(body) == {"status": "unhealthy", "version": "1.2.3-unhealthy"}
    assert get(f"{base_url}/")[0] == 200


@pytest.mark.parametrize("value", ["", "false", "0"])
def test_health_build_flag_off_values_stay_healthy(
    base_url: str, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.delenv("TASKFLOW_FORCE_UNHEALTHY", raising=False)
    monkeypatch.setenv("TASKFLOW_BUILD_UNHEALTHY", value)
    status, _, _ = get(f"{base_url}/health")
    assert status == 200


def test_index_escapes_version(base_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_VERSION", "<script>")
    status, ctype, body = get(f"{base_url}/")
    assert status == 200
    assert ctype.startswith("text/html")
    assert "&lt;script&gt;" in body
    assert "<script>" not in body


def test_request_log_escapes_control_characters(
    base_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    host, port = base_url.removeprefix("http://").split(":")
    with caplog.at_level(logging.INFO, logger="taskflow"):
        with socket.create_connection((host, int(port)), timeout=5) as sock:
            sock.sendall(b"GET /x\x1b[31mfake HTTP/1.0\r\n\r\n")
            while sock.recv(4096):
                pass
    messages = [r.getMessage() for r in caplog.records]
    assert any("\\x1b[31mfake" in m for m in messages)
    assert not any("\x1b" in m for m in messages)


def test_unknown_path_returns_404(base_url: str) -> None:
    status, _, body = get(f"{base_url}/nope")
    assert status == 404
    assert json.loads(body) == {"error": "not_found"}
