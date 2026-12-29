"""The audio library loads even when PATH lacks the Windows system folder."""

import ctypes.util
import os
import sys
from types import SimpleNamespace

import pytest

from dodaios.platform.soundcard_loader import import_soundcard


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DLL lookup")
def test_ole32_is_found_when_path_lacks_system32(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "soundcard", SimpleNamespace())
    monkeypatch.setenv("PATH", str(tmp_path))
    assert ctypes.util.find_library("ole32") is None
    import_soundcard()
    assert ctypes.util.find_library("ole32")
    assert os.environ["PATH"].startswith(str(tmp_path))


def test_path_is_untouched_when_the_library_is_already_found(monkeypatch):
    module = SimpleNamespace()
    monkeypatch.setitem(sys.modules, "soundcard", module)
    monkeypatch.setattr(ctypes.util, "find_library", lambda _name: "ole32.dll")
    before = os.environ.get("PATH")
    assert import_soundcard() is module
    assert os.environ.get("PATH") == before
