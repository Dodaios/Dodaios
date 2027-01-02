"""Import ``soundcard`` when the process PATH lacks the Windows system folder."""

from __future__ import annotations

import ctypes.util
import os
import sys
from types import ModuleType


def import_soundcard() -> ModuleType:
    """Return ``soundcard``, making ``ole32`` findable first.

    On Windows the library looks ``ole32`` up by bare name, which only searches
    PATH. Without System32 there the import fails, and with it wake-word playback
    matching and system-audio recording.
    """
    if sys.platform == "win32" and ctypes.util.find_library("ole32") is None:
        system32 = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
        os.environ["PATH"] = os.pathsep.join(filter(None, (os.environ.get("PATH"), system32)))
    import soundcard

    return soundcard
