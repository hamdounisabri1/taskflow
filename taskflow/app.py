"""TaskFlow: a minimal web app for the ReleaseGuard demo.

Standard library only, so the image has no third-party packages to patch.

Routes:
    GET /        a small HTML page showing the running version
    GET /health  200 {"status": "ok"}; 503 {"status": "unhealthy"} when
                 TASKFLOW_FORCE_UNHEALTHY (per environment, from settings.env) or
                 TASKFLOW_BUILD_UNHEALTHY (baked into one image by a -unhealthy tag)
                 is true (the failure and rollback demo)
"""

from __future__ import annotations

import html
import json
import logging
import os
import signal
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TRUTHY = {"1", "true", "yes", "on"}

log = logging.getLogger("taskflow")


def app_version() -> str:
    return os.environ.get("APP_VERSION", "dev")


def force_unhealthy() -> bool:
    """Read on every request, so the flag can be checked without a restart in tests."""
    return any(
        os.environ.get(name, "").strip().lower() in TRUTHY
        for name in ("TASKFLOW_FORCE_UNHEALTHY", "TASKFLOW_BUILD_UNHEALTHY")
    )


class Handler(BaseHTTPRequestHandler):
    server_version = "TaskFlow"
    sys_version = ""

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._health()
        elif path == "/":
            self._index()
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def _health(self) -> None:
        if force_unhealthy():
            body = {"status": "unhealthy", "version": app_version()}
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, body)
        else:
            self._json(HTTPStatus.OK, {"status": "ok", "version": app_version()})

    def _index(self) -> None:
        version = html.escape(app_version())
        page = (
            "<!doctype html><html lang=en><meta charset=utf-8>"
            "<title>TaskFlow</title>"
            f"<h1>TaskFlow</h1><p>Version <code>{version}</code></p>"
        )
        self._send(HTTPStatus.OK, page.encode(), "text/html; charset=utf-8")

    def _json(self, status: HTTPStatus, body: dict[str, str]) -> None:
        self._send(status, json.dumps(body).encode(), "application/json")

    def _send(self, status: HTTPStatus, payload: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # The request line is client input: escape control characters (as the stock handler
        # does) so a crafted path can't forge log lines or inject terminal escapes.
        message = (format % args).translate(self._control_char_table)
        log.info("%s %s", self.address_string(), message)


def make_server(host: str, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    host = os.environ.get("HOST", "0.0.0.0")  # noqa: S104 (container listens on all interfaces)
    port = int(os.environ.get("PORT", "8080"))
    server = make_server(host, port)
    # docker stop sends SIGTERM; shut down cleanly instead of being killed after the grace period.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    log.info("TaskFlow %s listening on %s:%d", app_version(), host, port)
    try:
        server.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
