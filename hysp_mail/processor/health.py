"""Processor health registry and lightweight HTTP server for K8s probes."""

from __future__ import annotations

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

DEFAULT_POLL_STALE_SECONDS = 120.0


class SubscriberHealth:
    """Tracks subscriber thread liveness and optional receive-loop heartbeats."""

    def __init__(self, *, poll_stale_seconds: float = DEFAULT_POLL_STALE_SECONDS) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, threading.Thread] = {}
        self._poll_required: dict[str, bool] = {}
        self._last_poll: dict[str, float] = {}
        self.poll_stale_seconds = poll_stale_seconds

    def register(self, name: str, thread: threading.Thread, *, poll_required: bool) -> None:
        with self._lock:
            self._subscribers[name] = thread
            self._poll_required[name] = poll_required
            if poll_required:
                self._last_poll[name] = time.monotonic()

    def touch_poll(self, name: str) -> None:
        with self._lock:
            self._last_poll[name] = time.monotonic()

    def is_healthy(self) -> bool:
        now = time.monotonic()
        with self._lock:
            return self._is_healthy_locked(now)

    def _is_healthy_locked(self, now: float) -> bool:
        if not self._subscribers:
            return False
        for name, thread in self._subscribers.items():
            if not thread.is_alive():
                return False
            if not self._poll_required.get(name, False):
                continue
            last = self._last_poll.get(name)
            if last is None or (now - last) > self.poll_stale_seconds:
                return False
        return True

    def status_payload(self) -> dict[str, object]:
        now = time.monotonic()
        with self._lock:
            subscribers = {
                name: {
                    "alive": thread.is_alive(),
                    "poll_required": self._poll_required.get(name, False),
                    "last_poll_age_s": (round(now - self._last_poll[name], 1) if name in self._last_poll else None),
                }
                for name, thread in self._subscribers.items()
            }
            healthy = self._is_healthy_locked(now)
        return {
            "status": "healthy" if healthy else "unhealthy",
            "service": "hysp-mail-processor",
            "subscribers": subscribers,
        }


processor_health = SubscriberHealth()


def start_health_server(
    port: int,
    shutdown_event: threading.Event,
    *,
    health: SubscriberHealth | None = None,
) -> ThreadingHTTPServer:
    """Start a background HTTP server; returns the server instance."""
    registry = health or processor_health

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A003
            logger.debug("health %s - %s", self.address_string(), format % args)

        def do_GET(self) -> None:  # noqa: N802
            if self.path != "/health":
                self.send_error(404)
                return
            healthy = registry.is_healthy()
            body = json.dumps(registry.status_payload()).encode("utf-8")
            self.send_response(200 if healthy else 503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    thread = threading.Thread(
        target=_serve_until_shutdown,
        args=(server, shutdown_event),
        name="processor-health",
        daemon=True,
    )
    thread.start()
    logger.info("Processor health server listening on :%s/health", port)
    return server


def _serve_until_shutdown(server: ThreadingHTTPServer, shutdown_event: threading.Event) -> None:
    server.timeout = 1.0
    while not shutdown_event.is_set():
        server.handle_request()
    server.server_close()


def supervised_subscriber(
    name: str,
    fn: Callable[[threading.Event], None],
    shutdown_event: threading.Event,
    *,
    health: SubscriberHealth | None = None,
    poll_required: bool,
    restart_delay_s: float = 5.0,
) -> None:
    """Run a subscriber function with health registration and automatic restart."""
    registry = health or processor_health
    registry.register(name, threading.current_thread(), poll_required=poll_required)
    while not shutdown_event.is_set():
        try:
            fn(shutdown_event)
        except Exception:
            logger.exception("%s subscriber exited with error", name)
        if shutdown_event.is_set():
            break
        logger.warning("%s subscriber restarting in %.0fs", name, restart_delay_s)
        shutdown_event.wait(restart_delay_s)
