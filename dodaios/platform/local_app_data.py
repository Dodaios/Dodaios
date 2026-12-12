"""Resolve the Windows shell folder used by installed browsers."""

import os


def real_local_app_data() -> str | None:
    """The real per-user Local AppData folder from the shell, or None off Windows.

    Asked from the shell rather than read from %LOCALAPPDATA%, which a launcher
    or an isolated test instance may point elsewhere: the browser's profiles
    are always in the user's real folder.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes  # noqa: PLC0415
        import uuid  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        folder = uuid.UUID("{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}")  # FOLDERID_LocalAppData
        guid = (ctypes.c_byte * 16).from_buffer_copy(folder.bytes_le)
        path = wintypes.LPWSTR()
        shell32 = ctypes.WinDLL("shell32")
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path)) != 0:
            return None
        try:
            return path.value
        finally:
            ctypes.WinDLL("ole32").CoTaskMemFree(path)
    except (OSError, AttributeError, ValueError):  # no shell folder API: callers use %LOCALAPPDATA%
        return None
