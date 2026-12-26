"""The token store and its locks live in core; the old paths re-export the same objects.

Each lock, thread-local, lock table and class exists once per process, whichever path
is imported first. Code on the old path and code on the new path block each other, in
threads and in processes. Only temporary folders are used; the child processes get
their own made-up home folders and run no store operation.
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import site
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import dodaios.core.credential_lock as core_lock
import dodaios.core.plugin_token_store as core_store
import dodaios.marketplace as marketplace_pkg
import dodaios.marketplace.credential_lock as old_lock
import dodaios.marketplace.token_store as old_store
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from tests.unit.marketplace import test_credential_lock as lock_tests

_REPO = Path(__file__).resolve().parents[3]
OLD_L, NEW_L = "dodaios.marketplace.credential_lock", "dodaios.core.credential_lock"
OLD_S, NEW_S = "dodaios.marketplace.token_store", "dodaios.core.plugin_token_store"
EXPORTS = ("TokenStore", "Tokens", "TokenBackend", "KeyringBackend", "InMemoryBackend")

_IDENTITY_CHILD = r"""
import importlib
import json
import sys

for name in sys.argv[1:]:
    importlib.import_module(name)
import dodaios.core.credential_lock as nl
import dodaios.core.plugin_token_store as ns
import dodaios.marketplace as pkg
import dodaios.marketplace.credential_lock as ol
import dodaios.marketplace.token_store as os_

out = {}
for old, new in ((ol, nl), (os_, ns)):
    out[old.__name__] = {n: getattr(old, n) is getattr(new, n) for n in old.__all__}
out["package"] = {
    n: getattr(pkg, n) is getattr(ns, n)
    for n in ("TokenStore", "Tokens", "TokenBackend", "KeyringBackend", "InMemoryBackend")
}
out["state"] = {
    "lock_fns_share_core_globals": ol.storage_lock.__wrapped__.__globals__ is vars(nl)
    and ol.refresh_lock.__wrapped__.__globals__ is vars(nl),
    "store_lock_fn": os_.storage_lock is nl.storage_lock,
    "store_fns_share_core_globals": os_.TokenStore.save.__globals__ is vars(ns),
    "no_foreign_copy": all(
        getattr(m, n).__module__ in (nl.__name__, ns.__name__)
        for m, n in ((nl, "storage_lock"), (nl, "refresh_lock"), (ns, "TokenStore"), (ns, "Tokens"))
    ),
}
print(json.dumps(out))
"""


def _env(home: Path) -> dict[str, str]:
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
        # The child's home moved, so name the parent's user packages: a machine
        # that installed the app's dependencies with --user still finds them.
        PYTHONUSERBASE=site.getuserbase(),
    )
    return env


@pytest.fixture
def lock_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary 'user data folder'; the default lock directory is below it."""
    home = tmp_path / "home"
    data = home / "Dodaios"
    data.mkdir(parents=True)
    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: data)
    return home


@pytest.fixture
def holders():
    started: list[lock_tests._Holder] = []
    yield started
    for holder in started:
        holder.kill()


# ------------------------------------------------------------------ one object per name


def test_the_old_modules_re_export_the_very_same_objects() -> None:
    for old, new in ((old_lock, core_lock), (old_store, core_store)):
        assert old.__all__
        for name in old.__all__:
            assert getattr(old, name) is getattr(new, name), name


def test_the_old_modules_offer_the_public_names_and_no_private_ones() -> None:
    public_store = {
        "REAUTH_PROVIDER_REJECTED", "REAUTH_CLIENT_REJECTED", "REAUTH_CLIENT_MISSING",
        "REAUTH_REFRESH_MISSING", "REAUTH_ROTATION_LOST", "Tokens", "TokenBackend",
        "KeyringBackend", "ChunkedBackend", "InMemoryBackend", "TokenStore", "log",
        "storage_lock",
    }  # fmt: skip
    public_lock = {"storage_lock", "refresh_lock"}
    assert set(old_store.__all__) == public_store
    assert set(old_lock.__all__) == public_lock
    for module in (old_store, old_lock):
        assert not [n for n in vars(module) if n.startswith("_") and not n.startswith("__")]


def test_the_marketplace_package_still_exports_the_same_store_objects() -> None:
    for name in EXPORTS:
        assert getattr(marketplace_pkg, name) is getattr(core_store, name)
        assert name in marketplace_pkg.__all__


def test_the_old_modules_hold_nothing_but_imports_and_an_export_list() -> None:
    for module in (old_lock, old_store):
        tree = ast.parse(Path(module.__file__).read_text("utf-8-sig"))
        for node in tree.body:
            is_doc = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            is_all = isinstance(node, ast.Assign) and [
                t.id for t in node.targets if isinstance(t, ast.Name)
            ] == ["__all__"]
            assert is_doc or is_all or isinstance(node, ast.ImportFrom), ast.dump(node)[:80]
        assert "__getattr__" not in vars(module)
        assert sys.modules[module.__name__] is module
        assert module.__file__ and module.__file__.endswith(module.__name__.split(".")[-1] + ".py")


def test_core_modules_do_not_import_the_marketplace() -> None:
    for module in (core_lock, core_store):
        tree = ast.parse(Path(module.__file__).read_text("utf-8-sig"))
        imported = {
            n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
        } | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not [m for m in imported if m.startswith("dodaios.marketplace")]


def test_the_logger_is_named_after_the_core_module() -> None:
    import logging

    assert core_store.log is old_store.log
    assert core_store.log is logging.getLogger("dodaios.core.plugin_token_store")
    assert core_store.log.name == "dodaios.core.plugin_token_store"


# ------------------------------------------------------------------ fresh processes


_ORDERS = [
    (OLD_S, NEW_S, OLD_L, NEW_L),
    (NEW_S, OLD_S, NEW_L, OLD_L),
    (OLD_L, NEW_L, OLD_S, NEW_S),
    (NEW_L, NEW_S, OLD_L, OLD_S),
    ("dodaios.marketplace", NEW_L),
    ("dodaios.core.music_service", OLD_S),
]


@pytest.mark.parametrize("order", _ORDERS, ids=[str(i) for i in range(len(_ORDERS))])
def test_identity_holds_in_a_fresh_process_whichever_path_comes_first(
    order: tuple[str, ...], tmp_path: Path
) -> None:
    out = subprocess.run(
        [sys.executable, "-B", "-c", _IDENTITY_CHILD, *order],
        capture_output=True,
        text=True,
        env=_env(tmp_path),
        timeout=180,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=True,
    )
    result = json.loads(out.stdout.strip().splitlines()[-1])
    flat = {
        f"{group}.{name}": same for group, names in result.items() for name, same in names.items()
    }
    assert flat and all(flat.values()), [k for k, v in flat.items() if not v]


# ------------------------------------------------------------------ the two paths block each other


@pytest.mark.parametrize("first,second", [(old_lock, core_lock), (core_lock, old_lock)])
def test_two_threads_on_different_paths_exclude_each_other(first, second) -> None:
    held = threading.Event()
    release = threading.Event()
    entered = threading.Event()

    def holder() -> None:
        with first.storage_lock():
            held.set()
            release.wait(30)

    def contender() -> None:
        held.wait(30)
        with second.storage_lock():
            entered.set()

    threads = [threading.Thread(target=holder), threading.Thread(target=contender)]
    for thread in threads:
        thread.start()
    held.wait(30)
    assert not entered.wait(0.5)
    release.set()
    for thread in threads:
        thread.join(30)
    assert entered.is_set()


@pytest.mark.parametrize("first,second", [(old_lock, core_lock), (core_lock, old_lock)])
def test_a_nested_lock_on_the_other_path_is_the_same_reentrant_lock(
    first, second, tmp_path: Path
) -> None:
    with first.storage_lock(shared=True, directory=tmp_path):
        assert core_lock._STORAGE_LOCAL.held is True
        with second.storage_lock(shared=True, directory=tmp_path):
            pass
    assert core_lock._STORAGE_LOCAL.held is False


@pytest.mark.parametrize("first,second", [(old_lock, core_lock), (core_lock, old_lock)])
def test_a_refresh_on_one_path_makes_the_other_path_wait(first, second) -> None:
    async def run() -> None:
        async with first.refresh_lock("both-paths"):
            with pytest.raises(TimeoutError, match="already in progress"):
                async with second.refresh_lock("both-paths", wait_seconds=0.2):
                    pass
        async with second.refresh_lock("both-paths", wait_seconds=0.5):
            pass

    asyncio.run(run())


@pytest.mark.parametrize("held_by,waits_on", [(NEW_L, old_lock), (OLD_L, core_lock)])
def test_a_process_on_one_path_blocks_a_thread_on_the_other(
    held_by: str, waits_on, lock_home: Path, holders: list[lock_tests._Holder]
) -> None:
    holder = lock_tests._hold(holders, lock_home, "storage", module=held_by)
    entered = threading.Event()

    def contender() -> None:
        with waits_on.storage_lock(shared=True):
            entered.set()

    thread = threading.Thread(target=contender)
    thread.start()
    assert not entered.wait(0.7)
    assert holder.release() == "RELEASED"
    thread.join(30)
    assert entered.is_set()


@pytest.mark.parametrize("held_by,waits_on", [(NEW_L, old_lock), (OLD_L, core_lock)])
def test_a_process_on_one_path_holding_a_refresh_file_blocks_the_other_path(
    held_by: str, waits_on, lock_home: Path, holders: list[lock_tests._Holder]
) -> None:
    holder = lock_tests._hold(holders, lock_home, "refresh", "cross", module=held_by)

    async def run() -> None:
        started = time.monotonic()
        with pytest.raises(TimeoutError, match="already in progress"):
            async with waits_on.refresh_lock("cross", shared=True, wait_seconds=0.6):
                pass
        assert time.monotonic() - started >= 0.5

    asyncio.run(run())
    holder.release()
    asyncio.run(_enter_once(waits_on))


async def _enter_once(module) -> None:
    async with module.refresh_lock("cross", shared=True, wait_seconds=20):
        pass


def test_the_two_paths_create_the_same_lock_files(tmp_path: Path) -> None:
    folders = {}
    for label, module in (("old", old_lock), ("core", core_lock)):
        folder = tmp_path / label
        with module.storage_lock(shared=True, directory=folder):
            folders[label] = sorted(os.listdir(folder))
    assert folders["old"] == folders["core"] == ["plugin-storage.lock"]


def test_old_and_new_logger_names_are_handled_alike() -> None:
    import logging

    old_logger = logging.getLogger("dodaios.marketplace.token_store")
    new_logger = core_store.log
    for logger in (old_logger, new_logger):
        assert logger.level == 0 and logger.propagate is True
        assert not logger.handlers and not logger.filters
        assert logger.getEffectiveLevel() == logging.getLogger().getEffectiveLevel()
    assert old_logger is not new_logger
