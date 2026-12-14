"""Unit tests for opt-in ntfy push notifications."""

from __future__ import annotations

import asyncio
import urllib.error
import urllib.request
from typing import Any

import pytest

from dodaios.core.config import JarvisConfig, NtfyConfig
from dodaios.notifications import (
    NtfyNotifier,
    NtfyValidationError,
    notify_long_turn,
    validate_ntfy_url,
)


class _FakeResponse:
    def __init__(self, status: int = 200) -> None:
        self.status = status

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_validate_ntfy_url_accepts_https_and_rejects_ssrf_and_bad_schemes() -> None:
    assert validate_ntfy_url("https://ntfy.sh/dodaios-alerts") == "https://ntfy.sh/dodaios-alerts"

    bad_urls = [
        "",
        "file:///etc/passwd",
        "ftp://ntfy.sh/topic",
        "https://user:pass@ntfy.sh/topic",
        "https://ntfy.sh/",
        "http://169.254.169.254/latest/meta-data",
        "http://127.0.0.1:8080/topic",
        "http://localhost:8080/topic",
        "http://10.0.0.5/topic",
    ]
    for url in bad_urls:
        with pytest.raises(NtfyValidationError):
            validate_ntfy_url(url)

    # DNS resolution SSRF guard
    with pytest.raises(NtfyValidationError):
        validate_ntfy_url("https://evil.example/topic", resolve_host=lambda _h: ["169.254.169.254"])

    # Self-hosted private LAN allowed only when explicitly opted in (metadata stays blocked)
    assert validate_ntfy_url("http://192.168.1.10:8080/mytopic", allow_private=True)
    with pytest.raises(NtfyValidationError):
        validate_ntfy_url("http://169.254.169.254/topic", allow_private=True)


def test_notifier_respects_enabled_flag_and_min_duration_threshold() -> None:
    sent_requests: list[urllib.request.Request] = []

    def fake_open(req: urllib.request.Request, timeout: float = 5.0) -> _FakeResponse:
        assert timeout > 0
        sent_requests.append(req)
        return _FakeResponse(200)

    notifier = NtfyNotifier(
        enabled=True,
        topic_url="https://ntfy.sh/dodaios-test",
        min_duration_s=30.0,
        secret_getter=lambda _k, _e: "tok_secret_123",
        opener=fake_open,
        resolve_host=lambda _h: ["93.184.216.34"],
    )

    # Too short -> skipped without HTTP call
    assert not notifier.notify_turn_complete(title="Quick", message="Done", duration_s=12.5)
    assert len(sent_requests) == 0

    # Meets threshold -> delivered with bearer token from get_secret
    assert notifier.notify_turn_complete(
        title="Build done",
        message="All gates passed",
        duration_s=45.0,
        tags=("white_check_mark",),
    )
    assert len(sent_requests) == 1
    req = sent_requests[0]
    assert req.full_url == "https://ntfy.sh/dodaios-test"
    assert req.get_header("Authorization") == "Bearer tok_secret_123"
    assert req.get_header("Title") == "Build done"
    assert req.get_header("Tags") == "white_check_mark"
    assert req.data == b"All gates passed"


def test_notifier_handles_network_failure_gracefully() -> None:
    def failing_open(_req: Any, timeout: float = 5.0) -> Any:
        raise urllib.error.URLError("connection refused")

    notifier = NtfyNotifier(
        enabled=True,
        topic_url="https://ntfy.sh/dodaios-fail",
        min_duration_s=0.0,
        secret_getter=lambda _k, _e: None,
        opener=failing_open,
        resolve_host=lambda _h: ["93.184.216.34"],
    )
    assert notifier.notify_turn_complete(title="Oops", message="Test", duration_s=5.0) is False


def test_notifier_async_and_config_wiring() -> None:
    cfg = JarvisConfig(
        ntfy=NtfyConfig(enabled=False, topic_url="https://ntfy.sh/test", min_duration_s=10.0)
    )
    assert notify_long_turn(cfg, title="Disabled", message="No-op", duration_s=99.0) is False

    notifier = NtfyNotifier(
        enabled=True,
        topic_url="https://ntfy.sh/dodaios-async",
        min_duration_s=5.0,
        secret_getter=lambda _k, _e: None,
        opener=lambda _req, timeout=5.0: _FakeResponse(200),
        resolve_host=lambda _h: ["93.184.216.34"],
    )
    delivered = asyncio.run(
        notifier.notify_turn_complete_async(title="Async", message="Finished", duration_s=8.0)
    )
    assert delivered is True
