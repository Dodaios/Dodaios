"""The fast-boot desktop bind must survive the self-restart port-release race.

Live forensic (2026-06-25): after an in-app restart the app "shut down but
never came back" — the relauncher spawned a fresh instance, but the fast-boot
desktop backend (``_desktop_backend_main``) treated *any* port-bind failure as
"another instance is already running", focused a (now dead) window and quit.
The real cause is timing: the just-exited old process is still releasing the
admin port for a few hundred ms, so the first bind fails *transiently* — NOT
because a second live instance holds it.

``_serve_bootstrap_with_retry`` fixes that: it retries the bind a few times
before concluding "already running". The single-instance lock (acquired later)
stays the authoritative "is another instance live?" check — this only stops a
transient post-restart bind race from being misread.
"""
from __future__ import annotations

import asyncio

from dodaios.ui.web.launcher import _serve_bootstrap_with_retry


class _FakeBootstrap:
    """Stand-in for FastBootstrap whose ``serve`` either binds or raises once."""

    def __init__(self, *, fail: bool) -> None:
        self._fail = fail
        self.served = False

    async def serve(self, host: str, port: int) -> None:
        if self._fail:
            raise OSError("address already in use")
        self.served = True


def _factory_sequence(fail_count: int):
    """A FastBootstrap factory whose first ``fail_count`` instances fail to bind
    and every later one binds cleanly — one fresh object per attempt, mirroring
    the production retry (a failed bind is never reused)."""
    made: list[_FakeBootstrap] = []

    def factory() -> _FakeBootstrap:
        fb = _FakeBootstrap(fail=len(made) < fail_count)
        made.append(fb)
        return fb

    return factory, made


def test_binds_on_first_attempt_with_no_backoff() -> None:
    """Port is free (the normal start): the first bind wins, zero delay."""
    loop = asyncio.new_event_loop()
    try:
        factory, made = _factory_sequence(fail_count=0)
        slept: list[float] = []
        bootstrap = _serve_bootstrap_with_retry(
            loop, "127.0.0.1", 47821, _factory=factory, _sleep=slept.append
        )
        assert bootstrap is not None
        assert bootstrap.served is True
        assert len(made) == 1
        assert slept == []
    finally:
        loop.close()


def test_recovers_from_transient_post_restart_bind_failure() -> None:
    """The restart race: the old process is still releasing the port, so the
    first two binds fail transiently — a retry must bind and return the live
    bootstrap, NOT conclude 'already running'."""
    loop = asyncio.new_event_loop()
    try:
        factory, made = _factory_sequence(fail_count=2)
        slept: list[float] = []
        bootstrap = _serve_bootstrap_with_retry(
            loop,
            "127.0.0.1",
            47821,
            attempts=5,
            delay=0.4,
            _factory=factory,
            _sleep=slept.append,
        )
        assert bootstrap is not None, "must come up, not bounce as 'already running'"
        assert bootstrap.served is True
        assert len(made) == 3, "bound on the third attempt"
        assert slept == [0.4, 0.4], "backed off before each retry, not after success"
    finally:
        loop.close()


def test_gives_up_when_port_stays_busy() -> None:
    """A genuinely live second instance never frees the port: after every
    attempt the retry returns None so the caller maps it to 'already running'
    (the single-instance lock then confirms)."""
    loop = asyncio.new_event_loop()
    try:
        factory, made = _factory_sequence(fail_count=99)
        slept: list[float] = []
        bootstrap = _serve_bootstrap_with_retry(
            loop,
            "127.0.0.1",
            47821,
            attempts=4,
            delay=0.2,
            _factory=factory,
            _sleep=slept.append,
        )
        assert bootstrap is None
        assert len(made) == 4, "tried exactly `attempts` times"
        assert slept == [0.2, 0.2, 0.2], "slept between attempts, not after the last"
    finally:
        loop.close()


def test_real_bootstrap_on_a_held_port_returns_none_instead_of_killing_the_thread() -> None:
    """The real server, not a fake: uvicorn ends a failed bind with SystemExit.

    The fakes above raise OSError, so they never saw it. Uncaught, SystemExit
    ended the backend thread on the first attempt without setting ``app_ready``,
    and every launch against a running instance or the background service
    showed nothing for 60 s.
    """
    import socket

    from dodaios.ui.web.fast_bootstrap import FastBootstrap

    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen()
    port = held.getsockname()[1]
    loop = asyncio.new_event_loop()
    try:
        slept: list[float] = []
        bootstrap = _serve_bootstrap_with_retry(
            loop,
            "127.0.0.1",
            port,
            attempts=2,
            delay=0.0,
            _factory=FastBootstrap,
            _sleep=slept.append,
        )
        assert bootstrap is None
        assert slept == [0.0], "retried once, then reported the port as held"
    finally:
        loop.close()
        held.close()


# ---------------------------------------------------------------------------
# A background service holds the port: ask it to hand back before binding
# ---------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds


def test_no_background_service_costs_no_wait() -> None:
    from dodaios.ui.web.service_handover import ask as _ask_background_service_for_port

    clock = _Clock()
    asked: list[str] = []
    result = _ask_background_service_for_port(
        "127.0.0.1", 47821,
        _find_pid=lambda: None,
        _request=lambda: asked.append("request"),
        _port_held=lambda _h, _p: True,
        _sleep=clock.sleep, _now=clock.now,
    )
    assert result is False
    assert asked == []
    assert clock.slept == []


def test_a_running_service_is_asked_first_and_the_port_is_waited_for() -> None:
    from dodaios.ui.web.service_handover import ask as _ask_background_service_for_port

    clock = _Clock()
    asked: list[float] = []
    # The service lets go of the port 0.7 s after it was asked.
    result = _ask_background_service_for_port(
        "127.0.0.1", 47821,
        _find_pid=lambda: 4242,
        _request=lambda: asked.append(clock.now()),
        _port_held=lambda _h, _p: clock.now() < 0.7,
        _sleep=clock.sleep, _now=clock.now,
    )
    assert result is True
    assert asked == [0.0], "the hand-back must be requested before any waiting"
    assert 0.7 <= clock.t < 0.9


def test_a_service_that_keeps_the_port_is_not_waited_for_forever() -> None:
    from dodaios.ui.web.service_handover import ask as _ask_background_service_for_port

    clock = _Clock()
    result = _ask_background_service_for_port(
        "127.0.0.1", 47821, wait_s=3.0,
        _find_pid=lambda: 4242,
        _request=lambda: None,
        _port_held=lambda _h, _p: True,
        _sleep=clock.sleep, _now=clock.now,
    )
    # Asked, so the caller still removes the request; the bind then fails as before.
    assert result is True
    assert 3.0 <= clock.t < 3.2


def test_a_persistent_server_is_never_asked_to_hand_back(monkeypatch) -> None:
    from dodaios.core import background_service as bg
    from dodaios.ui.web.service_handover import ask as _ask_background_service_for_port

    monkeypatch.setattr(bg, "read_marker", lambda: {"pid": 4242, "persistent": True})
    asked: list[str] = []
    result = _ask_background_service_for_port(
        "127.0.0.1", 47821,
        _find_pid=lambda: 4242,
        _request=lambda: asked.append("request"),
        _port_held=lambda _h, _p: True,
    )
    assert result is False
    assert asked == []


def test_a_request_that_cannot_be_written_does_not_stop_the_start(monkeypatch) -> None:
    from dodaios.core import background_service as bg
    from dodaios.ui.web.service_handover import ask as _ask_background_service_for_port

    monkeypatch.setattr(bg, "read_marker", lambda: {"pid": 4242})

    def unwritable() -> None:
        raise OSError("state folder is read-only")

    clock = _Clock()
    result = _ask_background_service_for_port(
        "127.0.0.1", 47821,
        _find_pid=lambda: 4242, _request=unwritable,
        _port_held=lambda _h, _p: True,
        _sleep=clock.sleep, _now=clock.now,
    )
    assert result is False
    assert clock.slept == []


def test_port_answers_tells_a_listener_from_a_free_port() -> None:
    import socket

    from dodaios.ui.web.service_handover import port_answers as _port_answers

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        assert _port_answers("127.0.0.1", port) is True
    finally:
        listener.close()
    assert _port_answers("127.0.0.1", port) is False


def test_a_bind_that_fails_all_the_same_removes_the_request(monkeypatch) -> None:
    from dodaios.ui.web import service_handover

    cleared: list[str] = []
    monkeypatch.setattr(service_handover, "ask", lambda host, port: True)
    monkeypatch.setattr(service_handover, "clear", lambda: cleared.append("cleared"))

    assert service_handover.bind(True, 47821, lambda: None) == (None, False)
    assert cleared == ["cleared"]

    cleared.clear()
    assert service_handover.bind(True, 47821, lambda: "bootstrap") == ("bootstrap", True)
    assert cleared == []


def test_a_dev_instance_without_the_lock_asks_nobody(monkeypatch) -> None:
    from dodaios.ui.web import service_handover

    def must_not_ask(host: str, port: int) -> bool:
        raise AssertionError("a --no-lock instance asked the service to leave")

    monkeypatch.setattr(service_handover, "ask", must_not_ask)

    assert service_handover.bind(False, 47821, lambda: "bootstrap") == ("bootstrap", False)


def test_the_request_is_removed_once_the_lock_is_decided(monkeypatch) -> None:
    import pytest

    from dodaios.ui.web import service_handover

    cleared: list[str] = []
    monkeypatch.setattr(service_handover, "clear", lambda: cleared.append("cleared"))

    assert service_handover.finish(True, lambda: "lock") == "lock"
    assert cleared == ["cleared"]

    def busy() -> None:
        raise RuntimeError("another instance holds the lock")

    with pytest.raises(RuntimeError):
        service_handover.finish(True, busy)
    assert cleared == ["cleared", "cleared"]

    assert service_handover.finish(False, lambda: "lock") == "lock"
    assert cleared == ["cleared", "cleared"]
