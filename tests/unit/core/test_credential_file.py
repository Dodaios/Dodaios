"""The credential file never loses a key silently and never calls one gone that is there."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import keyring.core
import pytest
from keyring.backends import fail

import dodaios.core.config as cfg
from dodaios.core.credential_file import kept_in, unreadable_copy, why_not_saved

SLOT, ENV = "openai_api_key", "OPENAI_API_KEY"
GOOD = json.dumps({f"{cfg.KEYRING_SERVICE}\x00{SLOT}": "CANARY"}).encode()


@pytest.fixture(autouse=True)
def store_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A host without an OS store: the file is all there is."""
    monkeypatch.setattr(keyring.core, "_keyring_backend", fail.Keyring())
    monkeypatch.setattr(cfg, "_KEYRING_BACKEND_READY", False)
    monkeypatch.setattr(cfg, "_FILE_BACKEND_ACTIVE", False)
    monkeypatch.setattr(cfg, "_PLATFORM_KEYRING_BACKEND", None)
    monkeypatch.setattr(cfg, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv(ENV, raising=False)
    (tmp_path / "data").mkdir()
    return tmp_path / "data" / "credentials.json"


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
def test_what_an_editor_saved_hides_no_key(store_file: Path, encoding: str) -> None:
    store_file.write_text(GOOD.decode(), encoding=encoding)
    assert cfg.get_secret(SLOT, ENV) == "CANARY"
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is True
    assert b"CANARY" not in store_file.read_bytes()


@pytest.mark.parametrize("raw", [GOOD + b"}", GOOD[:-1], b"[]"], ids=["stray", "cut", "no-object"])
def test_a_damaged_file_is_not_a_deleted_key(store_file: Path, raw: bytes) -> None:
    store_file.write_bytes(raw)
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is False
    assert store_file.read_bytes() == raw


def test_an_unreadable_file_is_not_a_deleted_key(
    store_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_file.write_bytes(GOOD)
    real = Path.read_bytes

    def deny(self: Path) -> bytes:
        if self == store_file:
            raise PermissionError(13, "denied", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", deny)
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is False


def test_a_save_works_beside_a_damaged_file_and_keeps_what_it_held(store_file: Path) -> None:
    store_file.write_bytes(GOOD[:-1])
    assert cfg.set_secret("groq_api_key", "NEW") is True
    assert cfg.get_secret("groq_api_key", "") == "NEW"
    [aside] = store_file.parent.glob("credentials.json.unreadable-*")
    assert aside.read_bytes() == GOOD[:-1]


@pytest.mark.parametrize("raw", [GOOD[:-1], GOOD.replace(b"openai", b"\\u006fpenai")[:-1]])
def test_a_deletion_is_not_verified_while_a_damaged_copy_is_kept(
    store_file: Path, raw: bytes
) -> None:
    """Nobody can tell what is in it, however the name is written there."""
    store_file.write_bytes(raw)
    cfg.set_secret("groq_api_key", "NEW")
    [aside] = store_file.parent.glob("credentials.json.unreadable-*")
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is False
    assert cfg.delete_secret("groq_api_key", env_fallback="GROQ_API_KEY") is False
    assert cfg.get_secret("groq_api_key", "") is None  # gone from the store all the same
    aside.write_bytes(GOOD)  # one that can be read is cleaned like the store itself
    assert cfg.delete_secret("groq_api_key", env_fallback="GROQ_API_KEY") is True
    assert b"CANARY" in aside.read_bytes()
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is True
    assert b"CANARY" not in aside.read_bytes()


def test_only_a_file_nobody_can_read_lets_the_caller_finish(
    store_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    """Where the key may still be in use, the deletion stays a plain failure."""
    store_file.write_bytes(GOOD[:-1])
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is False
    assert unreadable_copy(SLOT) == cfg.unreadable_credential_file() == store_file
    assert str(store_file) in caplog.text
    (tmp_path / ".env").write_bytes(f"{ENV}=\xff".encode("latin-1"))  # cannot be cleaned
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is False
    assert (unreadable_copy(SLOT), kept_in(SLOT)) == (None, tmp_path / ".env")
    (tmp_path / ".env").unlink()
    store_file.write_bytes(GOOD)

    def busy(self: Path) -> bytes:
        raise OSError(24, "Too many open files", str(self))

    with monkeypatch.context() as full:
        full.setattr(Path, "read_bytes", busy)
        assert cfg.delete_secret(SLOT, env_fallback=ENV) is False
        assert kept_in(SLOT) == store_file
        assert unreadable_copy(SLOT) is cfg.unreadable_credential_file() is None


def test_a_damaged_file_beside_a_working_os_store_is_named(
    store_file: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    rows: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(cfg, "_KEYRING_BACKEND_READY", True)
    monkeypatch.setattr(keyring, "get_password", lambda *name: rows.get(name))
    monkeypatch.setattr(keyring, "set_password", lambda *row: rows.update({row[:2]: row[2]}))
    monkeypatch.setattr(keyring, "delete_password", lambda *name: rows.pop(name, None))
    store_file.write_bytes(GOOD[:-1])
    assert cfg.set_secret(SLOT, "NEW") is True
    assert rows
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is False
    assert (rows, unreadable_copy(SLOT)) == ({}, store_file)
    assert str(store_file) in caplog.text


@pytest.fixture
def clock(store_file: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Another program holds the file until ``free_at``: Windows answers "permission denied"."""
    clock = SimpleNamespace(now=100.0, free_at=0.0, time=lambda: 1_800_000_000)
    clock.monotonic = lambda: clock.now
    clock.sleep = lambda seconds: setattr(clock, "now", clock.now + seconds)
    real = Path.read_bytes

    def held(self: Path) -> bytes:
        if self == store_file and clock.now < clock.free_at:
            raise PermissionError(13, "in use", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", held)
    monkeypatch.setattr(cfg.credential_file, "time", clock)
    store_file.write_bytes(GOOD)
    return clock


def test_a_file_in_use_for_a_moment_is_waited_for(
    store_file: Path, clock: SimpleNamespace
) -> None:
    clock.free_at = clock.now + 0.3
    assert cfg.get_secret(SLOT, ENV) == "CANARY"
    clock.free_at = clock.now + 0.3
    assert cfg.set_secret("groq_api_key", "NEW") is True
    assert (cfg.get_secret(SLOT, ENV), cfg.get_secret("groq_api_key", "")) == ("CANARY", "NEW")
    clock.free_at = clock.now + 0.3
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is True
    assert b"CANARY" not in store_file.read_bytes()
    # Beside it only the names of what was saved, for the uninstaller.
    assert set(os.listdir(store_file.parent)) == {store_file.name, "saved-secret-names.txt"}
    if os.name == "posix":  # both are for this account alone
        assert {file.stat().st_mode & 0o777 for file in store_file.parent.iterdir()} == {0o600}


def test_a_file_that_stays_in_use_refuses_the_save_and_is_left_alone(
    store_file: Path, clock: SimpleNamespace
) -> None:
    start, clock.free_at = clock.now, clock.now + 3
    assert cfg.get_secret(SLOT, ENV) is None
    assert cfg.set_secret("groq_api_key", "NEW") is cfg.set_secret("groq_api_key", "2") is False
    assert str(store_file) in why_not_saved("")
    # The key is in use again after that, so it is not called deleted either.
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is False
    assert (kept_in(SLOT), unreadable_copy(SLOT)) == (store_file, None)
    assert clock.now - start < 1  # waited for once, not at every read
    clock.now = clock.free_at
    assert (store_file.read_bytes(), os.listdir(store_file.parent)) == (GOOD, [store_file.name])
    assert cfg.get_secret(SLOT, ENV) == "CANARY"
    assert cfg.set_secret("groq_api_key", "NEW") is True


def test_every_damaged_file_that_is_put_aside_is_kept(
    store_file: Path, clock: SimpleNamespace
) -> None:
    """Also two of them within one second."""
    for raw in (GOOD[:-1], GOOD[:-2]):
        store_file.write_bytes(raw)
        assert cfg.set_secret("groq_api_key", "NEW") is True
    kept = store_file.parent.glob("credentials.json.unreadable-*")
    assert [file.read_bytes() for file in sorted(kept)] == [GOOD[:-1], GOOD[:-2]]


def test_a_save_that_fails_leaves_the_stored_keys_alone(
    store_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No free file handle, say: that tells nothing about the file."""
    store_file.write_bytes(GOOD)

    def exhausted(self: Path) -> bytes:
        raise OSError(24, "Too many open files", str(self))

    with monkeypatch.context() as busy:
        busy.setattr(Path, "read_bytes", exhausted)
        assert cfg.set_secret("groq_api_key", "NEW") is False
    store_file.write_bytes(GOOD[:-1])  # damaged, and the new file cannot be written
    with monkeypatch.context() as busy:
        busy.setattr(cfg.credential_file.os, "open", lambda *_a: exhausted(store_file))
        assert cfg.set_secret("groq_api_key", "NEW") is False
    assert [entry.name for entry in store_file.parent.iterdir()] == ["credentials.json"]


@pytest.mark.parametrize("raw", [b"", b"\0" * 40])
def test_a_file_emptied_by_a_power_cut_holds_no_key(store_file: Path, raw: bytes) -> None:
    store_file.write_bytes(raw)
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is True


def test_a_copy_in_the_folder_the_store_moved_away_from_is_deleted_too(
    store_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project folder was not writable for a while, so keys went to the user's own."""
    left, now = tmp_path / "checkout", tmp_path / "user"
    left.mkdir()
    now.mkdir()
    monkeypatch.delenv("JARVIS_DATA_DIR")
    monkeypatch.setattr(cfg, "DATA_DIR", left)
    monkeypatch.setattr(cfg, "_resolve_writable_data_dir", lambda: now)
    for folder in (left, now):
        (folder / "credentials.json").write_bytes(GOOD)
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is True
    assert not [f for f in (left, now) if b"CANARY" in (f / "credentials.json").read_bytes()]
    # One that has become read-only holds at most a copy: it is named, and stops nothing.
    (left / "credentials.json").write_bytes(GOOD)
    real_open = os.open

    def read_only(path: Path, *args: int) -> int:
        if Path(path).parent == left:
            raise PermissionError(13, "denied", str(path))
        return real_open(path, *args)

    with monkeypatch.context() as frozen:
        frozen.setattr(cfg.credential_file.os, "open", read_only)
        assert cfg.delete_secret(SLOT, env_fallback=ENV) is False
        assert unreadable_copy(SLOT) == cfg.unreadable_credential_file() == left / store_file.name
        assert kept_in(SLOT) is None
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is True
    assert unreadable_copy(SLOT) is cfg.unreadable_credential_file() is None
    # One this account cannot read is another account's: Dodaios could never use it.
    (left / "credentials.json").write_bytes(b"not for this account")
    monkeypatch.setattr(cfg.os, "access", lambda path, _mode: Path(path).parent != left)
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is True


@pytest.mark.parametrize(
    "line",
    ["export {}=CANARY", "  export  {} = 'CANARY'", '"{}"=CANARY', "{}=CANARY"],
)
def test_every_spelling_of_the_key_in_dotenv_is_removed(tmp_path: Path, line: str) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"GEMINI_API_KEY=keep\n{line.format(ENV)}\n# {ENV} is unset\n", "utf-8")
    assert cfg.delete_secret(SLOT, env_fallback=ENV) is True
    assert dotenv.read_text("utf-8") == f"GEMINI_API_KEY=keep\n# {ENV} is unset\n"


def test_a_deleted_sign_in_is_named_and_stays_masked_while_a_file_may_hold_it(
    store_file: Path,
) -> None:
    from dodaios.core import redact
    from dodaios.core.plugin_token_store import Tokens, TokenStore, delete_tokens

    store, value = TokenStore(), "Zx81kQ4mPw7Lr2Vt9Bn5"
    store.save("notes", Tokens(access=value))
    kept = store_file.with_name(f"{store_file.name}.unreadable-1767225600")
    kept.write_bytes(b"{")
    assert delete_tokens(store, "notes") == (kept, None)
    assert store.load("notes") is None
    assert value not in redact.redact_secrets(f"401 for {value}")
    assert not redact._RETIRED, "it is not forgotten after a while"
