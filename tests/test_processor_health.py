"""Tests for processor health registry and HTTP endpoint."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

from hysp_mail.processor.health import SubscriberHealth, start_health_server


def _fetch_health(port: int) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_subscriber_health_healthy_when_alive_and_poll_fresh():
    health = SubscriberHealth(poll_stale_seconds=120.0)
    thread = threading.current_thread()
    health.register("inbound", thread, poll_required=True)
    health.touch_poll("inbound")
    assert health.is_healthy() is True


def test_subscriber_health_unhealthy_when_poll_stale():
    health = SubscriberHealth(poll_stale_seconds=0.01)
    thread = threading.current_thread()
    health.register("inbound", thread, poll_required=True)
    health.touch_poll("inbound")
    time.sleep(0.02)
    assert health.is_healthy() is False


def test_subscriber_health_poll_not_required_only_checks_alive():
    health = SubscriberHealth(poll_stale_seconds=0.01)
    thread = threading.current_thread()
    health.register("rule-eval", thread, poll_required=False)
    time.sleep(0.02)
    assert health.is_healthy() is True


def test_health_server_returns_503_when_unhealthy():
    health = SubscriberHealth(poll_stale_seconds=120.0)
    shutdown = threading.Event()
    port = 18080
    start_health_server(port, shutdown, health=health)

    try:
        status, _body = _fetch_health(port)
        assert status == 503

        thread = threading.Thread(target=lambda: None)
        thread.start()
        thread.join()
        health.register("inbound", thread, poll_required=False)

        status, body = _fetch_health(port)
        assert status == 503
        assert body["status"] == "unhealthy"
        assert body["subscribers"]["inbound"]["alive"] is False
    finally:
        shutdown.set()


def test_health_server_returns_200_when_healthy():
    health = SubscriberHealth(poll_stale_seconds=120.0)
    shutdown = threading.Event()
    port = 18081
    start_health_server(port, shutdown, health=health)

    try:
        health.register("inbound", threading.current_thread(), poll_required=True)
        health.touch_poll("inbound")

        status, body = _fetch_health(port)
        assert status == 200
        assert body["status"] == "healthy"
    finally:
        shutdown.set()
