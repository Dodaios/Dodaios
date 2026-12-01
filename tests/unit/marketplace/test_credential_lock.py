"""The locks around plugin credential transactions and refreshes, pinned.

Only temporary folders are used. A lock taken without an explicit ``directory`` would
land in the person's own data folder, so every test either passes ``directory`` or
points ``dodaios.core.paths.user_data_dir`` at a temporary one first. The child
processes get their own made-up home folders and refuse to run if their data folder
is anywhere else.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from filelock import FileLock

import dodaios.marketplace.credential_lock as cl
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

LOCK_MODULE = "dodaios.marketplace.credential_lock"
_REPO = Path(__file__).resolve().parents[3]

_CHILD = r"""
import asyncio
import importlib
import sys
from pathlib import Path

module_name, mode, plugin_id, root = sys.argv[1:5]
from dodaios.core.paths import user_data_dir

if not Path(user_data_dir()).resolve().is_relative_to(Path(root).resolve()):
    print("OUTSIDE", flush=True)
    sys.exit(3)
lock_module = importlib.import_module(module_name)


async def main():
    if mode == "storage":
        with lock_module.storage_lock(shared=True):
            print("READY", flush=True)
            sys.stdin.read()
    else:
        async with lock_module.refresh_lock(plugin_id, shared=True):
            print("READY", flush=True)
            sys.stdin.read()
    print("RELEASED", flush=True)


asyncio.run(main())
"""


@pytest.fixture
def lock_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary 'user data folder'; the default lock directory is below it."""
    home = tmp_path / "home"
    data = home / "Dodaios"
    data.mkdir(parents=True)
    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: data)
    return home


def _child_env(home: Path) -> dict[str, str]:
    plain = ("SYSTEMROOT", "PATH", "TEMP", "TMP")  # never anything credential-like
    env = {name: os.environ[name] for name in plain if name in os.environ}
    env.update(
        LOCALAPPDATA=str(home),
        HOME=str(home),
        USERPROFILE=str(home),
        JARVIS_DATA_DIR=str(home / "data"),
        PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring",
        PYTHONPATH=str(_REPO),
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
    )
    return env


class _Holder:
    """A child process that holds one credential lock until told to let go."""

    def __init__(
        self, home: Path, mode: str, plugin_id: str = "p", module: str = LOCK_MODULE
    ) -> None:
        self.proc = subprocess.Popen(  # noqa: S603 - our own interpreter and code
            [sys.executable, "-B", "-c", _CHILD, module, mode, plugin_id, str(home)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=_child_env(home),
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        assert self.proc.stdout is not None
        self.first = self.proc.stdout.readline().strip()

    def release(self) -> str:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.close()
        rest = self.proc.stdout.read().strip()
        self.proc.wait(timeout=60)
        return rest

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=30)


@pytest.fixture
def holders():
    started: list[_Holder] = []
    yield started
    for holder in started:
        holder.kill()


def _hold(holders: list[_Holder], *args: str, **kwargs: str) -> _Holder:
    holder = _Holder(*args, **kwargs)
    holders.append(holder)
    assert holder.first == "READY"
    return holder


# ------------------------------------------------------------------ names and folders


def test_lock_files_have_fixed_names_in_the_given_directory(tmp_path: Path) -> None:
    folder = tmp_path / "a" / "b"
    path = cl._lock_path("plugin-storage.lock", folder)  # noqa: SLF001
    assert path == folder / "plugin-storage.lock" and folder.is_dir()
    with cl.storage_lock(shared=True, directory=folder):
        assert (folder / "plugin-storage.lock").exists()


def test_the_default_folder_is_credential_locks_in_the_user_data_folder(lock_home: Path) -> None:
    path = cl._lock_path("x.lock")  # noqa: SLF001
    assert path == lock_home / "Dodaios" / "credential-locks" / "x.lock"
    assert path.parent.is_dir()


def test_a_refresh_lock_file_is_named_after_the_hash_of_the_plugin_id(tmp_path: Path) -> None:
    async def run() -> None:
        async with cl.refresh_lock("some-plugin", shared=True, directory=tmp_path):
            digest = hashlib.sha256(b"some-plugin").hexdigest()
            assert os.listdir(tmp_path) == [f"plugin-refresh-{digest}.lock"]

    asyncio.run(run())


def test_without_the_shared_flag_no_folder_and_no_file_is_made(tmp_path: Path) -> None:
    folder = tmp_path / "never"

    async def run() -> None:
        async with cl.refresh_lock("p", directory=folder):
            pass

    with cl.storage_lock(directory=folder):
        pass
    asyncio.run(run())
    assert not folder.exists()


def test_the_module_state_objects_have_the_same_types() -> None:
    assert type(cl._STORAGE_LOCK) is type(threading.RLock())  # noqa: SLF001
    assert isinstance(cl._STORAGE_LOCAL, threading.local)  # noqa: SLF001
    assert type(cl._REFRESH_GUARD) is type(threading.Lock())  # noqa: SLF001
    assert isinstance(cl._REFRESH_LOCKS, dict)  # noqa: SLF001


# ------------------------------------------------------------------ the storage lock


def test_the_storage_lock_is_reentrant_and_takes_the_file_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import filelock

    made: list[Path] = []
    real = filelock.FileLock

    def counting(path, *args, **kwargs):
        made.append(Path(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(filelock, "FileLock", counting)
    with cl.storage_lock(shared=True, directory=tmp_path):
        with cl.storage_lock(shared=True, directory=tmp_path):
            with cl.storage_lock():
                assert cl._STORAGE_LOCAL.held is True  # noqa: SLF001
    assert made == [tmp_path / "plugin-storage.lock"]
    assert cl._STORAGE_LOCAL.held is False  # noqa: SLF001


def test_two_threads_never_hold_the_storage_lock_together() -> None:
    inside = 0
    peak = 0
    guard = threading.Lock()

    def work() -> None:
        nonlocal inside, peak
        for _ in range(20):
            with cl.storage_lock():
                with guard:
                    inside += 1
                    peak = max(peak, inside)
                time.sleep(0.001)
                with guard:
                    inside -= 1

    threads = [threading.Thread(target=work) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert peak == 1


def test_an_error_releases_both_the_thread_lock_and_the_file_lock(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="boom"):
        with cl.storage_lock(shared=True, directory=tmp_path):
            raise ValueError("boom")
    assert cl._STORAGE_LOCAL.held is False  # noqa: SLF001
    other = FileLock(tmp_path / "plugin-storage.lock")
    other.acquire(timeout=0)
    other.release()
    entered = threading.Event()

    def other_thread() -> None:
        with cl.storage_lock():
            entered.set()

    thread = threading.Thread(target=other_thread)
    thread.start()
    thread.join(10)
    assert entered.is_set()


def test_a_process_holding_the_file_blocks_the_lock_until_it_lets_go(
    lock_home: Path, holders: list[_Holder]
) -> None:
    holder = _hold(holders, lock_home, "storage")
    assert (lock_home / "Dodaios" / "credential-locks" / "plugin-storage.lock").exists()
    entered = threading.Event()
    failure: list[BaseException] = []

    def contender() -> None:
        try:
            with cl.storage_lock(shared=True):
                entered.set()
        except BaseException as exc:  # noqa: BLE001 - reported by the test
            failure.append(exc)

    thread = threading.Thread(target=contender)
    thread.start()
    assert not entered.wait(0.7)
    assert holder.release() == "RELEASED"
    thread.join(30)
    assert entered.is_set() and not failure


def test_a_stuck_holder_ends_in_a_busy_error_after_five_seconds(
    lock_home: Path, holders: list[_Holder]
) -> None:
    _hold(holders, lock_home, "storage")
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="^Plugin credential storage is busy$") as caught:
        with cl.storage_lock(shared=True):
            pytest.fail("the lock must not be granted")
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
    assert 4.5 <= time.monotonic() - started < 15
    assert cl._STORAGE_LOCAL.held is False  # noqa: SLF001
    with cl.storage_lock():  # the thread lock was released as well
        pass


def test_a_token_store_over_a_shared_backend_takes_the_file_lock(
    lock_home: Path, holders: list[_Holder]
) -> None:
    from dodaios.marketplace.token_store import ChunkedBackend, Tokens, TokenStore

    class Shared:
        shared_credentials = True

        def __init__(self) -> None:
            self.store: dict[str, str] = {}

        def get(self, key: str) -> str | None:
            return self.store.get(key)

        def set(self, key: str, value: str) -> None:
            self.store[key] = value

        def delete(self, key: str) -> None:
            self.store.pop(key, None)

    store = TokenStore(ChunkedBackend(Shared(), chunk_size=10))
    store.save("p", Tokens(access="fake-access"))
    # (Windows removes the lock file on release, so the folder is the proof of use.)
    assert (lock_home / "Dodaios" / "credential-locks").is_dir()
    holder = _hold(holders, lock_home, "storage")
    done = threading.Event()

    def load() -> None:
        store.load("p")
        done.set()

    thread = threading.Thread(target=load)
    thread.start()
    assert not done.wait(0.7)
    holder.release()
    thread.join(30)
    assert done.is_set()


def test_a_token_store_over_an_in_memory_backend_makes_no_lock_file(lock_home: Path) -> None:
    from dodaios.marketplace.token_store import ChunkedBackend, InMemoryBackend, Tokens, TokenStore

    store = TokenStore(ChunkedBackend(InMemoryBackend(), chunk_size=10))
    store.save("p", Tokens(access="fake-access"))
    store.load("p")
    store.delete("p")
    assert not (lock_home / "Dodaios" / "credential-locks").exists()


# ------------------------------------------------------------------ the refresh lock


def test_a_refresh_of_one_plugin_waits_for_the_other_and_two_plugins_run_together() -> None:
    order: list[str] = []

    async def refresh(plugin_id: str, tag: str, pause: float) -> None:
        async with cl.refresh_lock(plugin_id):
            order.append(f"{tag}-in")
            await asyncio.sleep(pause)
            order.append(f"{tag}-out")

    async def run() -> None:
        await asyncio.gather(
            refresh("same", "a", 0.2), refresh("same", "b", 0.0), refresh("other", "c", 0.0)
        )

    asyncio.run(run())
    assert order.index("a-out") < order.index("b-in")
    assert order.index("c-in") < order.index("a-out")


def test_a_refresh_that_waits_too_long_times_out_and_leaves_the_lock_usable() -> None:
    async def run() -> None:
        async with cl.refresh_lock("slow"):
            started = time.monotonic()
            with pytest.raises(TimeoutError, match="^Plugin refresh is already in progress$"):
                async with cl.refresh_lock("slow", wait_seconds=0.3):
                    pytest.fail("the lock must not be granted")
            assert 0.25 <= time.monotonic() - started < 5
        async with cl.refresh_lock("slow", wait_seconds=0.3):
            pass

    asyncio.run(run())


def test_cancelling_a_waiting_refresh_leaves_the_holder_and_the_lock_intact() -> None:
    async def run() -> None:
        async with cl.refresh_lock("c1"):
            waiter = asyncio.create_task(_enter("c1"))
            await asyncio.sleep(0.2)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            with pytest.raises(TimeoutError):
                async with cl.refresh_lock("c1", wait_seconds=0.1):
                    pass
        async with cl.refresh_lock("c1", wait_seconds=0.5):
            pass

    asyncio.run(run())


async def _enter(plugin_id: str) -> None:
    async with cl.refresh_lock(plugin_id):
        await asyncio.sleep(5)


def test_cancelling_a_running_refresh_releases_the_lock() -> None:
    async def run() -> None:
        holder = asyncio.create_task(_enter("c2"))
        await asyncio.sleep(0.2)
        holder.cancel()
        with pytest.raises(asyncio.CancelledError):
            await holder
        async with cl.refresh_lock("c2", wait_seconds=0.5):
            pass

    asyncio.run(run())


def test_an_error_in_a_refresh_releases_the_gate_and_the_file_lock(tmp_path: Path) -> None:
    async def run() -> None:
        with pytest.raises(ValueError, match="boom"):
            async with cl.refresh_lock("e1", shared=True, directory=tmp_path):
                raise ValueError("boom")
        digest = hashlib.sha256(b"e1").hexdigest()
        other = FileLock(tmp_path / f"plugin-refresh-{digest}.lock")
        other.acquire(timeout=0)
        other.release()
        async with cl.refresh_lock("e1", shared=True, directory=tmp_path, wait_seconds=0.5):
            pass

    asyncio.run(run())


def test_the_gate_table_keeps_one_lock_per_plugin_id() -> None:
    async def run() -> None:
        async with cl.refresh_lock("table-p"):
            first = cl._REFRESH_LOCKS["table-p"]  # noqa: SLF001
        async with cl.refresh_lock("table-p"):
            assert cl._REFRESH_LOCKS["table-p"] is first  # noqa: SLF001

    asyncio.run(run())


def test_a_process_holding_a_plugins_refresh_file_times_the_refresh_out(
    lock_home: Path, holders: list[_Holder]
) -> None:
    holder = _hold(holders, lock_home, "refresh", "fp")

    async def run() -> None:
        started = time.monotonic()
        with pytest.raises(TimeoutError, match="^Plugin refresh is already in progress$"):
            async with cl.refresh_lock("fp", shared=True, wait_seconds=0.6):
                pytest.fail("the lock must not be granted")
        assert 0.5 <= time.monotonic() - started < 10
        async with cl.refresh_lock("fp", wait_seconds=0.2):  # the in-process gate was released
            pass
        other = _later(holder)
        async with cl.refresh_lock("fp", shared=True, wait_seconds=20):
            pass
        await other

    asyncio.run(run())


async def _noop() -> None:
    return None


def _later(holder: _Holder):
    """Let the child go in the background shortly after the next lines start waiting."""
    timer = threading.Timer(0.5, holder.release)
    timer.start()
    return _noop()
