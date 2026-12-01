"""The plugin token store's stored names, formats and failure behaviour, pinned.

Every value here is made up and every store is in memory: the real credential
store is never reached (``tests/conftest.py`` also forces the keyring's fail
backend and a temporary data folder). ``token_store_failure_table.json`` holds the
exact backend call order of each operation and the outcome of failing each call in
turn. It was recorded from the code as it stood before the store moved into core.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import dodaios.marketplace.token_store as ts
from dodaios.marketplace.token_store import (
    REAUTH_CLIENT_MISSING,
    REAUTH_CLIENT_REJECTED,
    REAUTH_PROVIDER_REJECTED,
    REAUTH_REFRESH_MISSING,
    REAUTH_ROTATION_LOST,
    ChunkedBackend,
    InMemoryBackend,
    KeyringBackend,
    Tokens,
    TokenStore,
    _keyring_key,
)

_TABLE = Path(__file__).with_name("token_store_failure_table.json")
KEY = "plugin_p_tokens"


# ------------------------------------------------------------------ the failure harness


class FaultyBackend:
    """In-memory backend that records every call and raises on one chosen call."""

    def __init__(
        self,
        store: dict[str, str] | None = None,
        *,
        fail_at: int | None = None,
        best_effort: bool = False,
    ) -> None:
        self.store: dict[str, str] = store if store is not None else {}
        self.fail_at = fail_at
        self.trace: list[str] = []
        if best_effort:
            self.delete_best_effort = self._delete_best_effort  # type: ignore[method-assign]

    def _step(self, op: str, key: str) -> None:
        self.trace.append(f"{op} {key}")
        if self.fail_at == len(self.trace):
            raise RuntimeError(f"injected failure at call {len(self.trace)}")

    def get(self, key: str) -> str | None:
        self._step("get", key)
        return self.store.get(key)

    def set(self, key: str, value: str) -> None:
        self._step("set", key)
        self.store[key] = value

    def delete(self, key: str) -> None:
        self._step("delete", key)
        self.store.pop(key, None)

    def _delete_best_effort(self, key: str) -> None:
        self._step("delete_best_effort", key)
        self.store.pop(key, None)


def _tokens(label: str, size: int = 0) -> Tokens:
    return Tokens(
        access=f"fake-access-{label}-" + "a" * size,
        refresh=f"fake-refresh-{label}",
        expires_at=datetime(2031, 5, 6, 7, 8, 9, tzinfo=UTC),
        extra={"scope": "fake"},
    )


OLD_SMALL, NEW_SMALL = _tokens("old"), _tokens("new")
OLD_BIG, NEW_BIG = _tokens("old", 90), _tokens("new", 90)
_SECRET_FRAGMENTS = ("fake-access", "fake-refresh")


def _seed(store: dict[str, str], tokens: Tokens, chunk_size: int, times: int = 1) -> None:
    for _ in range(times):
        TokenStore(ChunkedBackend(FaultyBackend(store), chunk_size)).save("p", tokens)


def _legacy_chunks(store: dict[str, str], tokens: Tokens, size: int = 20) -> None:
    """The layout written before banks existed: header plus ``<key>__<i>`` pieces."""
    blob = tokens.to_json()
    pieces = [blob[i : i + size] for i in range(0, len(blob), size)]
    store[KEY] = f"\x00JCHUNKS\x00{len(pieces)}"
    for index, piece in enumerate(pieces):
        store[f"{KEY}__{index}"] = piece


def _legacy_plain(store: dict[str, str], tokens: Tokens) -> None:
    store[KEY] = tokens.to_json()


def _sparse(store: dict[str, str], tokens: Tokens) -> None:
    _legacy_plain(store, tokens)
    store[f"{KEY}__2"] = "fake-fragment"


def _blank(_store: dict[str, str], *_a: Any) -> None:
    return None


# name -> (chunk size, seed(store), operation(store) -> result, the "old" and "new" value)
SCENARIOS: dict[str, tuple[int, Any, Any, Tokens | None, Tokens | None]] = {
    "save_small_to_empty": (400, _blank, lambda s: s.save("p", NEW_SMALL), None, NEW_SMALL),
    "save_big_to_empty": (20, _blank, lambda s: s.save("p", NEW_BIG), None, NEW_BIG),
    "save_small_over_small": (
        400,
        lambda st: _seed(st, OLD_SMALL, 400),
        lambda s: s.save("p", NEW_SMALL),
        OLD_SMALL,
        NEW_SMALL,
    ),
    "save_big_over_big_bank0": (
        20,
        lambda st: _seed(st, OLD_BIG, 20),
        lambda s: s.save("p", NEW_BIG),
        OLD_BIG,
        NEW_BIG,
    ),
    "save_big_over_big_bank1": (
        20,
        lambda st: _seed(st, OLD_BIG, 20, times=2),
        lambda s: s.save("p", NEW_BIG),
        OLD_BIG,
        NEW_BIG,
    ),
    "save_small_over_big": (
        20,
        lambda st: _seed(st, OLD_BIG, 20),
        lambda s: s.save("p", Tokens(access="x")),
        OLD_BIG,
        Tokens(access="x"),
    ),
    "save_big_over_small": (
        20,
        lambda st: _seed(st, Tokens(access="x"), 20),
        lambda s: s.save("p", NEW_BIG),
        Tokens(access="x"),
        NEW_BIG,
    ),
    "save_big_over_legacy_chunks": (
        20,
        lambda st: _legacy_chunks(st, OLD_BIG),
        lambda s: s.save("p", NEW_BIG),
        OLD_BIG,
        NEW_BIG,
    ),
    "save_small_over_legacy_chunks": (
        400,
        lambda st: _legacy_chunks(st, OLD_BIG),
        lambda s: s.save("p", NEW_SMALL),
        OLD_BIG,
        NEW_SMALL,
    ),
    "delete_big": (20, lambda st: _seed(st, OLD_BIG, 20), lambda s: s.delete("p"), OLD_BIG, None),
    "delete_big_bank1": (
        20,
        lambda st: _seed(st, OLD_BIG, 20, times=2),
        lambda s: s.delete("p"),
        OLD_BIG,
        None,
    ),
    "delete_small": (
        400,
        lambda st: _seed(st, OLD_SMALL, 400),
        lambda s: s.delete("p"),
        OLD_SMALL,
        None,
    ),
    "delete_missing": (400, _blank, lambda s: s.delete("p"), None, None),
    "delete_legacy_chunks": (
        20,
        lambda st: _legacy_chunks(st, OLD_BIG),
        lambda s: s.delete("p"),
        OLD_BIG,
        None,
    ),
    "delete_legacy_sparse": (
        400,
        lambda st: _sparse(st, OLD_SMALL),
        lambda s: s.delete("p"),
        OLD_SMALL,
        None,
    ),
    "load_big": (20, lambda st: _seed(st, OLD_BIG, 20), lambda s: s.load("p"), OLD_BIG, OLD_BIG),
    "load_small": (
        400,
        lambda st: _seed(st, OLD_SMALL, 400),
        lambda s: s.load("p"),
        OLD_SMALL,
        OLD_SMALL,
    ),
    "load_legacy_chunks": (
        20,
        lambda st: _legacy_chunks(st, OLD_BIG),
        lambda s: s.load("p"),
        OLD_BIG,
        OLD_BIG,
    ),
    "compare_and_save_big": (
        20,
        lambda st: _seed(st, OLD_BIG, 20),
        lambda s: s.compare_and_save("p", OLD_BIG, NEW_BIG),
        OLD_BIG,
        NEW_BIG,
    ),
    "compare_and_save_lost_race": (
        20,
        lambda st: _seed(st, OLD_BIG, 20),
        lambda s: s.compare_and_save("p", NEW_SMALL, NEW_BIG),
        OLD_BIG,
        OLD_BIG,
    ),
    "compare_and_save_already_committed": (
        20,
        lambda st: _seed(st, NEW_BIG, 20),
        lambda s: s.compare_and_save("p", OLD_BIG, NEW_BIG),
        NEW_BIG,
        NEW_BIG,
    ),
}
BEST_EFFORT_VARIANTS = ("save_big_over_big_bank0", "save_small_over_big", "delete_big")


def _classify(
    store: dict[str, str], chunk_size: int, old: Tokens | None, new: Tokens | None
) -> str:
    try:
        loaded = TokenStore(ChunkedBackend(FaultyBackend(store), chunk_size)).load("p")
    except Exception as exc:  # noqa: BLE001 - the outcome is the value under test
        return f"unreadable: {type(exc).__name__}: {exc}"
    if loaded is None:
        return "none"
    if loaded == new:
        return "new"
    if loaded == old:
        return "old"
    return "other"


def _summarize(trace: list[str]) -> Any:
    """A short trace verbatim; a long one (the legacy scan of absent keys) by its hash."""
    if len(trace) <= 200:
        return trace
    digest = hashlib.sha256("|".join(trace).encode()).hexdigest()
    return {"length": len(trace), "first": trace[:40], "sha256": digest}


def run_scenario(name: str, *, best_effort: bool = False) -> dict[str, Any]:
    chunk_size, seed, operation, old, new = SCENARIOS[name]

    def attempt(fail_at: int | None) -> tuple[FaultyBackend, str | None, Any]:
        store: dict[str, str] = {}
        seed(store)
        backend = FaultyBackend(store, fail_at=fail_at, best_effort=best_effort)
        try:
            result = operation(TokenStore(ChunkedBackend(backend, chunk_size)))
        except Exception as exc:  # noqa: BLE001 - the outcome is the value under test
            return backend, f"{type(exc).__name__}: {exc}", None
        return backend, None, result

    clean, error, result = attempt(None)
    out: dict[str, Any] = {
        "trace": _summarize(clean.trace),
        "error": error,
        "result": repr(result) if result is None or isinstance(result, bool) else "tokens",
        "keys": sorted(clean.store),
        "steps": [],
    }
    keysets: list[list[str]] = []
    out["keysets"] = keysets
    for n in range(1, len(clean.trace) + 1):
        backend, error, _ = attempt(n)
        state = _classify(dict(backend.store), chunk_size, old, new)
        keys = sorted(backend.store)
        if keys not in keysets:
            keysets.append(keys)
        outcome = [error, state, keysets.index(keys)]
        # Runs of identical outcomes (a long scan of absent keys) are stored once:
        # [first failing call, last failing call, error, state afterwards, index into keysets].
        if out["steps"] and out["steps"][-1][2:] == outcome:
            out["steps"][-1][1] = n
        else:
            out["steps"].append([n, n, *outcome])
    return out


def all_scenarios() -> dict[str, dict[str, Any]]:
    table = {name: run_scenario(name) for name in SCENARIOS}
    for name in BEST_EFFORT_VARIANTS:
        table[f"{name}+best_effort"] = run_scenario(name, best_effort=True)
    return table


def _expected() -> dict[str, dict[str, Any]]:
    return json.loads(_TABLE.read_text("utf-8"))


@pytest.mark.parametrize("name", [*SCENARIOS, *(f"{n}+best_effort" for n in BEST_EFFORT_VARIANTS)])
def test_backend_calls_and_every_single_failure_are_unchanged(name: str) -> None:
    base, _, variant = name.partition("+")
    actual = run_scenario(base, best_effort=bool(variant))
    expected = _expected()[name]
    assert actual["trace"] == expected["trace"]
    assert actual["error"] == expected["error"]
    assert actual["result"] == expected["result"]
    assert actual["keys"] == expected["keys"]
    assert actual["steps"] == expected["steps"]
    assert actual["keysets"] == expected["keysets"]


def test_the_failure_table_covers_every_scenario() -> None:
    assert set(_expected()) == {*SCENARIOS, *(f"{n}+best_effort" for n in BEST_EFFORT_VARIANTS)}


@pytest.mark.parametrize("name", [*SCENARIOS])
def test_no_failed_step_leaks_a_token_or_secret(name: str) -> None:
    out = run_scenario(name)
    messages = [out["error"], *(step[2] for step in out["steps"]), *(s[3] for s in out["steps"])]
    for message in messages:
        for fragment in _SECRET_FRAGMENTS:
            assert fragment not in (message or "")


# ------------------------------------------------------------------ stored names and sentinels


def test_keyring_key_names_and_refused_ids() -> None:
    assert _keyring_key("gmail") == "plugin_gmail_tokens"
    assert _keyring_key("cal_com") == "plugin_cal_com_tokens"
    for bad in ("", "a/b", "a b"):
        with pytest.raises(ValueError, match="invalid plugin_id"):
            _keyring_key(bad)
    with pytest.raises(ValueError, match="invalid plugin_id: 'a b'"):
        TokenStore(InMemoryBackend()).save("a b", NEW_SMALL)


def test_sentinels_and_sizes_are_unchanged() -> None:
    assert ts._CHUNK_SENTINEL == "\x00JCHUNKS\x00"
    assert ts._BANK_SENTINEL == "\x00JCH2\x00"
    assert ts._CLEANUP_EXTENT_SUFFIX == "__extent"
    assert ts._HISTORIC_CHUNK_SIZE == 1000
    assert ChunkedBackend.DEFAULT_CHUNK_SIZE == 1000
    assert ts._LEGACY_TOKEN_SCAN_BUDGET_CHARS == 1024 * 1024
    assert ts._LEGACY_SPARSE_SCAN_SLOTS == 1049


def test_first_big_write_uses_bank_zero_and_the_second_switches_banks() -> None:
    store: dict[str, str] = {}
    chunked = ChunkedBackend(FaultyBackend(store), chunk_size=4)
    chunked.set(KEY, "abcdefghij")
    assert store == {
        KEY: "\x00JCH2\x000:3",
        f"{KEY}__b0_extent": "3",
        f"{KEY}__b0_0": "abcd",
        f"{KEY}__b0_1": "efgh",
        f"{KEY}__b0_2": "ij",
    }
    chunked.set(KEY, "0123456789ab")
    assert store == {
        KEY: "\x00JCH2\x001:3",
        f"{KEY}__b1_extent": "3",
        f"{KEY}__b1_0": "0123",
        f"{KEY}__b1_1": "4567",
        f"{KEY}__b1_2": "89ab",
    }
    assert chunked.get(KEY) == "0123456789ab"


def test_a_value_that_fits_one_entry_is_stored_bare_and_a_longer_one_is_split_by_size() -> None:
    store: dict[str, str] = {}
    chunked = ChunkedBackend(FaultyBackend(store), chunk_size=5)
    chunked.set(KEY, "12345")
    assert store == {KEY: "12345"}
    chunked.set(KEY, "123456")
    assert store[f"{KEY}__b0_0"] == "12345" and store[f"{KEY}__b0_1"] == "6"
    assert store[KEY] == "\x00JCH2\x000:2"
    with pytest.raises(ValueError, match="chunk_size must be positive"):
        ChunkedBackend(InMemoryBackend(), chunk_size=0)


def test_the_extent_marker_survives_an_interrupted_shrink_and_names_the_old_maximum() -> None:
    store: dict[str, str] = {}
    chunked = ChunkedBackend(FaultyBackend(store), chunk_size=4)
    _legacy_header = "\x00JCHUNKS\x00"
    store[KEY] = f"{_legacy_header}3"
    for index, piece in enumerate(("abcd", "efgh", "ij")):
        store[f"{KEY}__{index}"] = piece
    chunked.set(KEY, "ab")
    assert store == {KEY: "ab"}
    # an old chunk that survives a best-effort delete leaves the extent behind
    store2: dict[str, str] = {}
    backend = FaultyBackend(store2)
    chunked2 = ChunkedBackend(backend, chunk_size=4)
    store2[KEY] = f"{_legacy_header}3"
    for index, piece in enumerate(("abcd", "efgh", "ij")):
        store2[f"{KEY}__{index}"] = piece
    real_delete = backend.delete
    backend.delete = lambda key: None if key.endswith("__1") else real_delete(key)  # type: ignore[method-assign]
    chunked2.set(KEY, "ab")
    assert store2[f"{KEY}__extent"] == "3"
    assert store2[f"{KEY}__1"] == "efgh"


@pytest.mark.parametrize(
    "head",
    [
        "\x00JCH2\x00junk",
        "\x00JCH2\x002:1",
        "\x00JCH2\x000:0",
        "\x00JCH2\x000:1048577",
        "\x00JCH2\x00-1:1",
    ],
)
def test_a_bad_bank_manifest_is_refused(head: str) -> None:
    chunked = ChunkedBackend(FaultyBackend({KEY: head}))
    with pytest.raises(RuntimeError, match="^Invalid token storage manifest$"):
        chunked.get(KEY)


def test_bad_legacy_manifest_and_missing_pieces_raise_the_same_errors() -> None:
    with pytest.raises(RuntimeError, match=f"invalid chunk manifest for '{KEY}'"):
        ChunkedBackend(FaultyBackend({KEY: "\x00JCHUNKS\x00zz"})).get(KEY)
    with pytest.raises(RuntimeError, match=f"invalid chunk manifest for '{KEY}'"):
        ChunkedBackend(FaultyBackend({KEY: "\x00JCHUNKS\x000"})).get(KEY)
    with pytest.raises(RuntimeError, match=f"missing chunk 1/2 for '{KEY}'"):
        ChunkedBackend(FaultyBackend({KEY: "\x00JCHUNKS\x002", f"{KEY}__0": "x"})).get(KEY)
    with pytest.raises(RuntimeError, match="^Incomplete token storage generation$"):
        ChunkedBackend(FaultyBackend({KEY: "\x00JCH2\x000:2", f"{KEY}__b0_0": "x"})).get(KEY)


def test_a_bad_extent_is_refused_by_the_next_write_and_the_delete() -> None:
    chunked = ChunkedBackend(FaultyBackend({f"{KEY}__extent": "zero"}))
    with pytest.raises(RuntimeError, match=f"invalid cleanup extent for '{KEY}'"):
        chunked.set(KEY, "x")
    with pytest.raises(RuntimeError, match=f"invalid cleanup extent for '{KEY}'"):
        ChunkedBackend(FaultyBackend({f"{KEY}__extent": "0"})).delete(KEY)
    with pytest.raises(RuntimeError, match="^Invalid token storage extent$"):
        ChunkedBackend(FaultyBackend({f"{KEY}__b0_extent": "1048577"}), 4).set(KEY, "abcdefgh")


def test_the_windows_credential_size_limit_is_respected_by_the_default_chunk_size() -> None:
    limit = 1280  # UTF-16 characters of one Credential Manager entry

    class Limited(FaultyBackend):
        def set(self, key: str, value: str) -> None:
            if len(value) > limit:
                raise RuntimeError("blob too large")
            super().set(key, value)

    big = Tokens(access="fake-" + "é" * 4000, extra={"k": "v" * 900})
    store = TokenStore(ChunkedBackend(Limited()))
    store.save("p", big)
    assert store.load("p") == big
    with pytest.raises(RuntimeError, match="blob too large"):
        TokenStore(Limited()).save("p", big)


# ------------------------------------------------------------------ the JSON format


def test_to_json_is_compact_with_a_fixed_field_order() -> None:
    tokens = Tokens(
        access="fake-a",
        refresh="fake-r",
        expires_at=datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC),
        extra={"b": "2", "a": "1"},
        needs_reauth=True,
        reauth_reason=REAUTH_PROVIDER_REJECTED,
        reauth_at=datetime(2030, 2, 3, 4, 5, 6, tzinfo=UTC),
        reauth_retry_at=datetime(2030, 3, 4, 5, 6, 7, tzinfo=UTC),
    )
    assert tokens.to_json() == (
        '{"access":"fake-a","refresh":"fake-r","expires_at":"2030-01-02T03:04:05+00:00",'
        '"extra":{"b":"2","a":"1"},"needs_reauth":true,"reauth_reason":"provider_rejected",'
        '"reauth_at":"2030-02-03T04:05:06+00:00","reauth_retry_at":"2030-03-04T05:06:07+00:00"}'
    )
    assert Tokens(access="x").to_json() == (
        '{"access":"x","refresh":null,"expires_at":null,"extra":{},"needs_reauth":false,'
        '"reauth_reason":null,"reauth_at":null,"reauth_retry_at":null}'
    )
    assert Tokens.from_json(tokens.to_json()) == tokens


def test_reauth_codes_are_unchanged_and_round_trip() -> None:
    assert (
        REAUTH_PROVIDER_REJECTED,
        REAUTH_CLIENT_REJECTED,
        REAUTH_CLIENT_MISSING,
        REAUTH_REFRESH_MISSING,
        REAUTH_ROTATION_LOST,
    ) == (
        "provider_rejected",
        "client_rejected",
        "client_missing",
        "refresh_missing",
        "rotation_lost",
    )
    for code in (
        REAUTH_PROVIDER_REJECTED,
        REAUTH_CLIENT_REJECTED,
        REAUTH_CLIENT_MISSING,
        REAUTH_REFRESH_MISSING,
        REAUTH_ROTATION_LOST,
    ):
        flagged = Tokens(access="x", needs_reauth=True, reauth_reason=code)
        assert Tokens.from_json(flagged.to_json()).reauth_reason == code


def test_old_blobs_unknown_and_missing_fields_load_as_before() -> None:
    assert Tokens.from_json('{"access":"a"}') == Tokens(access="a")
    old = Tokens.from_json(
        '{"access":"a","refresh":"r","expires_at":"2030-01-02T03:04:05","extra":null}'
    )
    assert old.expires_at == datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert old.extra == {} and old.needs_reauth is False and old.reauth_reason is None
    unknown = Tokens.from_json('{"access":"a","future_field":{"x":1},"needs_reauth":1}')
    assert unknown == Tokens(access="a", needs_reauth=True)
    assert Tokens.from_json('{"access":"a","reauth_reason":7}').reauth_reason is None
    assert Tokens.from_json('{"access":"a","reauth_reason":""}').reauth_reason is None


def test_bad_stored_timestamps_in_the_reauth_fields_read_as_absent() -> None:
    blob = (
        '{"access":"a","reauth_at":"not a time","reauth_retry_at":5,'
        '"needs_reauth":true,"reauth_reason":"provider_rejected"}'
    )
    loaded = Tokens.from_json(blob)
    assert loaded.reauth_at is None and loaded.reauth_retry_at is None
    naive = Tokens.from_json('{"access":"a","reauth_at":"2030-01-02T03:04:05"}')
    assert naive.reauth_at == datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert ts._parse_utc("") is None and ts._parse_utc(None) is None


def test_a_bad_expiry_or_missing_access_is_reported_as_a_corrupted_blob() -> None:
    backend = InMemoryBackend()
    store = TokenStore(backend)
    backend.set("plugin_p_tokens", '{"access":"fake-access-q","expires_at":"yesterday"}')
    with pytest.raises(RuntimeError, match="^corrupted token blob for plugin 'p': ") as bad_time:
        store.load("p")
    assert "fake-access-q" not in str(bad_time.value)
    backend.set("plugin_p_tokens", '{"refresh":"fake-refresh-q"}')
    with pytest.raises(RuntimeError, match="^corrupted token blob for plugin 'p': 'access'$"):
        store.load("p")
    backend.set("plugin_p_tokens", "{not json")
    with pytest.raises(RuntimeError, match="^corrupted token blob for plugin 'p': "):
        store.load("p")
    backend.set("plugin_p_tokens", "[]")
    with pytest.raises(AttributeError):  # not a mapping: never wrapped, as before
        store.load("p")


def test_near_expiry_threshold_is_unchanged() -> None:
    soon = Tokens(access="x", expires_at=datetime.now(UTC).replace(microsecond=0))
    assert soon.is_near_expiry()
    assert not Tokens(access="x").is_near_expiry()
    far = Tokens(access="x", expires_at=datetime(2999, 1, 1, tzinfo=UTC))
    assert not far.is_near_expiry() and far.is_near_expiry(10**12)
    with pytest.raises(Exception):  # noqa: B017 - frozen dataclass
        soon.access = "y"  # type: ignore[misc]


# ------------------------------------------------------------------ the keyring backend


def test_keyring_backend_calls_the_config_helpers_with_the_same_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.core import config

    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(config, "get_secret", lambda *a, **k: calls.append(("get", a, k)) or "v")
    monkeypatch.setattr(config, "set_secret", lambda *a, **k: calls.append(("set", a, k)) or True)
    monkeypatch.setattr(
        config, "delete_secret", lambda *a, **k: calls.append(("delete", a, k)) or True
    )
    backend = KeyringBackend()
    assert backend.shared_credentials is True
    assert backend.get("k1") == "v"
    backend.set("k2", "fake-value")
    backend.delete("k3")
    backend.delete_best_effort("k4")
    assert calls == [
        ("get", ("k1",), {"env_fallback": None}),
        ("set", ("k2", "fake-value"), {}),
        ("delete", ("k3",), {}),
        ("delete", ("k4",), {}),
    ]


def test_keyring_backend_errors_name_the_key_and_never_the_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.core import config

    monkeypatch.setattr(config, "set_secret", lambda *_a, **_k: False)
    monkeypatch.setattr(config, "delete_secret", lambda *_a, **_k: False)
    backend = KeyringBackend()
    with pytest.raises(RuntimeError, match="^keyring set failed for 'k'$"):
        backend.set("k", "fake-value")
    with pytest.raises(RuntimeError, match="^keyring delete could not be verified for 'k'$"):
        backend.delete("k")
    backend.delete_best_effort("k")  # a failed housekeeping delete is not an error


def test_the_default_store_wraps_the_keyring_in_a_chunked_backend_and_touches_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.core import config

    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("the real credential helpers must not be reached")

    for name in ("get_secret", "set_secret", "delete_secret"):
        monkeypatch.setattr(config, name, boom)
    store = TokenStore()
    assert isinstance(store._backend, ChunkedBackend)  # noqa: SLF001
    assert isinstance(store._backend._backend, KeyringBackend)  # noqa: SLF001
    assert store.shared_credentials is True
    assert TokenStore(InMemoryBackend()).shared_credentials is False
    assert ChunkedBackend(InMemoryBackend()).shared_credentials is False


# ------------------------------------------------------------------ store semantics


def test_delete_is_verified_and_wraps_backend_errors() -> None:
    class Broken(InMemoryBackend):
        def delete(self, key: str) -> None:
            raise RuntimeError("fake-access-leak")

    store = TokenStore(Broken())
    store.save("p", NEW_SMALL)
    with pytest.raises(RuntimeError, match="^token deletion could not be verified for plugin 'p'$"):
        store.delete("p")


def test_compare_and_save_outcomes() -> None:
    store = TokenStore(InMemoryBackend())
    store.save("p", OLD_SMALL)
    assert store.compare_and_save("p", NEW_SMALL, NEW_SMALL) is False
    assert store.load("p") == OLD_SMALL
    assert store.compare_and_save("p", OLD_SMALL, NEW_SMALL) is True
    assert store.load("p") == NEW_SMALL
    assert store.compare_and_save("p", OLD_SMALL, NEW_SMALL) is True  # already committed


def test_the_logger_name_is_the_marketplace_one(caplog: pytest.LogCaptureFixture) -> None:
    assert ts.log.name == "dodaios.marketplace.token_store"

    class FailingOverflowRead(FaultyBackend):
        def get(self, key: str) -> str | None:
            if key.endswith("__0"):
                raise RuntimeError("probe failed")
            return super().get(key)

    with caplog.at_level(logging.DEBUG, logger="dodaios.marketplace.token_store"):
        ChunkedBackend(FailingOverflowRead(), chunk_size=400).set(KEY, "short")
    records = [r for r in caplog.records if "_clear_overflow" in r.getMessage()]
    assert records and {r.name for r in records} == {"dodaios.marketplace.token_store"}
    assert all("short" not in r.getMessage() for r in records)
