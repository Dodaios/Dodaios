"""Unit tests for dodaios.core.power_awake (F1 Keep Computer Awake)."""

from __future__ import annotations

import time

from dodaios.core.power_awake import KeepAwakeManager, _WindowsAwakeBackend


class _FakeBackend:
    mechanism = "fake"

    def __init__(self, *, succeed: bool = True) -> None:
        self.calls: list[bool] = []
        self.closed = False
        self._succeed = succeed

    def set_awake(self, awake: bool) -> bool:
        self.calls.append(awake)
        return self._succeed if awake else True

    def close(self) -> None:
        self.closed = True


def test_ref_counted_leases_acquire_once_and_release_on_last() -> None:
    backend = _FakeBackend()
    mgr = KeepAwakeManager(enabled=True, backend=backend, supported=True, platform_name="win32")

    assert mgr.status().active is False
    assert mgr.acquire("turn:1") is True
    assert mgr.acquire("turn:2") is True
    assert mgr.acquire("turn:2") is True  # idempotent
    assert backend.calls == [True]
    assert mgr.status().active_leases == 2

    assert mgr.release("turn:1") is True
    assert backend.calls == [True]
    assert mgr.status().active_leases == 1

    assert mgr.release("turn:2") is False
    assert backend.calls == [True, False]
    assert mgr.status().active is False
    assert mgr.status().active_leases == 0


def test_toggle_enabled_applies_live_with_running_turns() -> None:
    backend = _FakeBackend()
    mgr = KeepAwakeManager(enabled=False, backend=backend, supported=True, platform_name="darwin")

    assert mgr.acquire("turn:a") is False
    assert backend.calls == []

    st = mgr.set_enabled(True)
    assert st.active is True
    assert backend.calls == [True]

    st = mgr.set_enabled(False)
    assert st.active is False
    assert backend.calls == [True, False]


def test_unsupported_host_never_invokes_backend() -> None:
    backend = _FakeBackend()
    mgr = KeepAwakeManager(enabled=True, backend=backend, supported=False, platform_name="linux")

    assert mgr.acquire("turn:1") is False
    assert backend.calls == []
    st = mgr.status()
    assert st.supported is False
    assert st.active is False


def test_windows_backend_calls_setter_on_single_worker_thread() -> None:
    seen: list[tuple[int, int]] = []

    def _fake_setter(flags: int) -> int:
        import threading

        seen.append((threading.get_ident(), flags))
        return 1

    backend = _WindowsAwakeBackend(setter=_fake_setter)
    try:
        assert backend.set_awake(True) is True
        assert backend.set_awake(False) is True
        deadline = time.monotonic() + 2.0
        while len(seen) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(seen) == 2
        assert seen[0][0] == seen[1][0]  # same thread
        assert seen[0][1] == 0x80000001
        assert seen[1][1] == 0x80000000
    finally:
        backend.close()
