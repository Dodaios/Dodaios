"""Unit tests for the offline wake-corpus generator's path and ctypes lifecycle guards."""

from __future__ import annotations

import ctypes as c
import importlib.util
import os
import sys
import tempfile
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

_CORPUS_PATH = Path(__file__).resolve().parents[3] / "scripts" / "wake" / "corpus.py"


def _load_corpus_module(monkeypatch: pytest.MonkeyPatch, loader: Any) -> ModuleType:
    """Import scripts/wake/corpus.py with fake optional training dependencies."""
    monkeypatch.setitem(sys.modules, "espeakng_loader", loader)
    if "scipy" not in sys.modules:
        fake_signal = ModuleType("scipy.signal")
        fake_signal.resample_poly = lambda audio, _up, _down: audio  # type: ignore[attr-defined]
        fake_scipy = ModuleType("scipy")
        fake_scipy.signal = fake_signal  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "scipy", fake_scipy)
        monkeypatch.setitem(sys.modules, "scipy.signal", fake_signal)
    spec = importlib.util.spec_from_file_location("_test_wake_corpus", _CORPUS_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_espeak_data_dir_short_long_tmpdir_fallback_and_non_posix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mod = _load_corpus_module(monkeypatch, SimpleNamespace())

    short_path = "/opt/espeak-ng-data"
    with mod._espeak_data_dir(short_path) as resolved:
        assert resolved == short_path

    long_target = tmp_path / ("segment_" * 15) / "espeak-ng-data"
    assert len(str(long_target).encode("utf-8")) >= 100

    # Non-POSIX with an over-length path fails closed instead of overflowing eSpeak NG's buffer.
    monkeypatch.setattr(mod.os, "name", "nt")
    with pytest.raises(RuntimeError, match="100 UTF-8 bytes"):
        with mod._espeak_data_dir(str(long_target)):
            pass

    if os.name != "posix":
        return

    monkeypatch.setattr(mod.os, "name", "posix")
    long_target.mkdir(parents=True)

    # Normal POSIX shortening creates a <100-byte symlink and removes it on exit.
    with mod._espeak_data_dir(str(long_target)) as resolved:
        assert len(resolved.encode("utf-8")) < 100
        link_path = Path(resolved)
        assert link_path.is_symlink()
        assert link_path.resolve() == long_target.resolve()
    assert not link_path.exists()

    # Long $TMPDIR forces fallback to /tmp so the resulting path stays <100 UTF-8 bytes.
    long_tmp = tmp_path / ("very_long_tmpdir_" * 6)
    long_tmp.mkdir(parents=True)
    real_tmpdir = tempfile.TemporaryDirectory

    def _tmpdir_with_long_default(
        prefix: str = "",
        dir: str | None = None,  # noqa: A002
    ) -> tempfile.TemporaryDirectory[str]:
        return real_tmpdir(prefix=prefix, dir=str(long_tmp) if dir is None else dir)

    monkeypatch.setattr(mod.tempfile, "TemporaryDirectory", _tmpdir_with_long_default)
    with mod._espeak_data_dir(str(long_target)) as resolved:
        assert len(resolved.encode("utf-8")) < 100
        assert Path(resolved).is_symlink()
        assert resolved.startswith("/tmp/")  # noqa: S108
        fallback_link = Path(resolved)
    assert not fallback_link.exists()


def test_espeak_api_signatures_null_guard_and_finally_cleanup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[str] = []
    seen_callbacks: list[Any] = []
    symlink_alive_at_terminate: list[bool] = []
    if os.name == "posix":
        data_dir = tmp_path / ("nested_" * 16) / "espeak-ng-data"
        data_dir.mkdir(parents=True)
        raw_data_dir = str(data_dir)
    else:
        raw_data_dir = "C:/espeak-ng-data"
    active_data_path: list[str] = []

    class _Fn:
        def __init__(self, impl: Any) -> None:
            self._impl = impl
            self.argtypes: Any = None
            self.restype: Any = None

        def __call__(self, *args: Any) -> Any:
            return self._impl(*args)

    def _init(_out: int, _buf: int, path: bytes, _opts: int) -> int:
        active_data_path.append(path.decode("utf-8"))
        events.append("init")
        return 22050

    def _set_cb(cb: Any) -> None:
        seen_callbacks.append(cb)
        events.append("cb_clear" if not cb else "cb_set")

    def _set_voice(_name: bytes) -> int:
        # Exercise capture callback directly with NULL ptr and non-positive length, then fail.
        cb = seen_callbacks[-1]
        assert cb(0, 16, 0) == 0
        assert cb(12345, 0, 0) == 0
        assert cb(12345, -4, 0) == 0
        events.append("voice_fail")
        return 1

    def _terminate() -> int:
        events.append("terminate")
        if os.name == "posix" and active_data_path:
            symlink_alive_at_terminate.append(Path(active_data_path[0]).exists())
        return 0

    fake_synth = SimpleNamespace(
        espeak_Initialize=_Fn(_init),
        espeak_ng_SetRandSeed=_Fn(lambda _seed: events.append("seed")),
        espeak_SetSynthCallback=_Fn(_set_cb),
        espeak_SetVoiceByName=_Fn(_set_voice),
        espeak_SetParameter=_Fn(lambda *_a: 0),
        espeak_Synth=_Fn(lambda *_a: 0),
        espeak_Terminate=_Fn(_terminate),
    )
    fake_loader = SimpleNamespace(
        load_library=lambda: fake_synth,
        get_data_path=lambda: raw_data_dir,
    )
    mod = _load_corpus_module(monkeypatch, fake_loader)

    with pytest.raises(ValueError, match="de\\+m6"):
        mod.render(tmp_path / "out.npz", "test")

    assert events == ["init", "seed", "cb_set", "voice_fail", "cb_clear", "terminate"]
    assert c.cast(seen_callbacks[-1], c.c_void_p).value is None
    if os.name == "posix":
        assert symlink_alive_at_terminate == [True]
        assert not Path(active_data_path[0]).exists()

    assert fake_synth.espeak_Initialize.argtypes == [c.c_int, c.c_int, c.c_char_p, c.c_int]
    assert fake_synth.espeak_ng_SetRandSeed.argtypes == [c.c_long]
    assert fake_synth.espeak_SetSynthCallback.argtypes == [mod._SYNTH_CALLBACK]
    assert fake_synth.espeak_Synth.argtypes == [
        c.c_char_p,
        c.c_size_t,
        c.c_uint,
        c.c_int,
        c.c_uint,
        c.c_uint,
        c.c_void_p,
        c.c_void_p,
    ]
    assert fake_synth.espeak_Terminate.argtypes == []
    assert fake_synth.espeak_Terminate.restype is c.c_int
