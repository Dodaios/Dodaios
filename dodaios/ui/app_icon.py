"""Which icon the running app shows, and putting a new one on it live.

:func:`window_icon_path` is the active pet's face when ``[ui] pet_app_icon``
is on (docs/pets.md, "The app icon") and the product icon otherwise. While the
face is the icon, ``<DATA_DIR>/app-icon/active.json`` names it, so the shell
surfaces of every process follow it through
``dodaios.desktop_shell.active_icon``: the Start-Menu shortcut and taskbar pins
(where Windows takes the taskbar button's icon from), the per-window relaunch
icon, the title bars, the tray and the Dock. The desktop shortcut, the branded
launcher and the Linux ``.desktop`` entry keep the product icon.

A dev or other secondary instance keeps its own icon: that icon is how the
person tells the two apps apart, and the setting belongs to the default app.

:func:`refresh_app_icon` re-applies the choice when the setting or the pet
changes. On Windows it rewrites the shortcut and has the taskbar create the
app's button again (the shell reads a button's icon only then); macOS switches
the Dock icon; on Linux the window manager reads the icon when a window is
created, so the title bar follows at the next start while the tray follows at
once.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import tomllib
from collections.abc import Callable
from pathlib import Path

from loguru import logger

_listeners: list[Callable[[], None]] = []
_listeners_lock = threading.Lock()
#: ``(path, mtime_ns)`` -> ``[ui]``: the tray asks on every state change.
_ui_cache: dict[tuple[str, int], dict] = {}
#: The icon the last refresh put on the taskbar; the button is redrawn only on a change.
_shown_ico: list[Path] = []


def _ui_table() -> dict:
    """``[ui]`` of the config this process loaded; empty when it cannot be read."""
    from dodaios.core.config import resolve_config_path  # noqa: PLC0415

    path = resolve_config_path()
    try:
        key = (str(path), path.stat().st_mtime_ns)
        if key not in _ui_cache:
            with open(path, encoding="utf-8-sig") as fh:
                table = tomllib.loads(fh.read()).get("ui", {})
            _ui_cache.clear()
            _ui_cache[key] = table if isinstance(table, dict) else {}
        return _ui_cache[key]
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logger.debug("[ui] not readable for the app icon: {}", exc)
        return {}


def _pet_icon_files(enabled: bool | None, pet_id: str | None):  # noqa: ANN202 - PetAppIcon | None
    """The pet's icon files when the setting is on here, else ``None``."""
    from dodaios.core.instance import current_instance  # noqa: PLC0415

    if not current_instance().owns_ambient_duties:
        return None
    if enabled is None or pet_id is None:
        ui = _ui_table()
        enabled = bool(ui.get("pet_app_icon", False)) if enabled is None else enabled
        pet_id = str(ui.get("pet_id", "")) if pet_id is None else pet_id
    if not enabled:
        return None
    from dodaios.core.config import normalize_pet_id  # noqa: PLC0415
    from dodaios.core.pet_defaults import DEFAULT_PET_ID  # noqa: PLC0415
    from dodaios.ui.pets.app_icon import pet_app_icon  # noqa: PLC0415

    chosen = normalize_pet_id(pet_id) or DEFAULT_PET_ID
    return pet_app_icon(chosen) or pet_app_icon(DEFAULT_PET_ID)


def _sync_record(icon) -> None:  # noqa: ANN001 - PetAppIcon | None
    """Keep ``active.json`` naming the pet's icon while it is the app icon.

    The shell surfaces (Start-Menu shortcut, pins, relaunch icon) read it
    through ``dodaios.desktop_shell.active_icon``, in every process.
    """
    from dodaios.core.instance import current_instance  # noqa: PLC0415
    from dodaios.desktop_shell.active_icon import active_record_path  # noqa: PLC0415

    if not current_instance().owns_ambient_duties:
        return
    path = active_record_path()
    try:
        if icon is None:
            path.unlink(missing_ok=True)
            return
        text = json.dumps({"ico": str(icon.ico), "png": str(icon.png)})
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
    except OSError as exc:
        logger.warning("App icon record {} not updated: {}", path, exc)


def _resolve(enabled: bool | None, pet_id: str | None):  # noqa: ANN202 - PetAppIcon | None
    icon = _pet_icon_files(enabled, pet_id)
    _sync_record(icon)
    return icon


def window_icon_path(*, enabled: bool | None = None, pet_id: str | None = None) -> Path:
    """The ``.ico`` the running app's windows and tray show."""
    from dodaios.desktop_shell.icon_utils import project_icon_path  # noqa: PLC0415

    icon = _resolve(enabled, pet_id)
    return icon.ico if icon is not None else project_icon_path()


def window_icon_png(*, enabled: bool | None = None, pet_id: str | None = None) -> Path | None:
    """The PNG counterpart of :func:`window_icon_path` (Linux and macOS)."""
    icon = _resolve(enabled, pet_id)
    if icon is not None:
        return icon.png
    from dodaios.assets import bundled_app_icon_png  # noqa: PLC0415

    return bundled_app_icon_png()


def add_app_icon_listener(callback: Callable[[], None]) -> Callable[[], None]:
    """Call ``callback`` after every :func:`refresh_app_icon`; returns the remover."""
    with _listeners_lock:
        _listeners.append(callback)

    def remove() -> None:
        with _listeners_lock:
            if callback in _listeners:
                _listeners.remove(callback)

    return remove


def _own_windows() -> list[int]:
    """Visible, titled top-level windows of this process (Windows only)."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    pid = os.getpid()
    found: list[int] = []

    def _cb(hwnd, _lparam):  # noqa: ANN001, ANN202
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        titled = user32.GetWindowTextLengthW(hwnd) > 0
        if owner.value == pid and user32.IsWindowVisible(hwnd) and titled:
            found.append(int(hwnd))
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(_cb), 0)
    return found


def _regroup(hwnds: list[int]) -> None:
    """Make the taskbar draw the app's button anew, so it reads the new icon.

    Windows takes a button's icon from the Start-Menu shortcut of the window's
    AppUserModelID, and only when it creates the button. Moving the windows to
    a passing ID and back has it create the button again.
    """
    import pywintypes  # noqa: PLC0415
    from win32com.propsys import propsys  # noqa: PLC0415

    from dodaios.desktop_shell.icon_utils import APP_USER_MODEL_ID  # noqa: PLC0415

    key = (pywintypes.IID("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"), 5)  # AppUserModel.ID

    def set_id(value: str) -> None:
        for hwnd in hwnds:
            store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
            store.SetValue(key, propsys.PROPVARIANTType(value))
            store.Commit()

    set_id(f"{APP_USER_MODEL_ID}.IconChange")
    try:
        time.sleep(0.5)  # the shell has to see the windows leave the group
    finally:
        set_id(APP_USER_MODEL_ID)


def _refresh_windows(ico: Path) -> int:
    from dodaios.desktop_shell import icon_utils  # noqa: PLC0415

    # The button's icon comes from the shortcut: point it (and any pin) first.
    icon_utils.ensure_start_menu_shortcut(icon_path=ico)
    icon_utils.repair_taskbar_pins(icon_path=ico)
    hwnds = _own_windows()
    applied = 0
    for hwnd in hwnds:
        # The relaunch icon is stamped once per window; a new icon needs a new stamp.
        icon_utils._RELAUNCH_STAMPED.discard(hwnd)
        if icon_utils.set_window_icon_by_hwnd(hwnd, ico):
            applied += 1
    if hwnds and _shown_ico[-1:] != [ico]:
        _regroup(hwnds)
    _shown_ico[:] = [ico]
    return applied


def _refresh_dock(png: Path | None) -> None:
    if png is None or not png.is_file():
        return
    try:
        from AppKit import NSApplication, NSImage  # noqa: PLC0415
        from PyObjCTools import AppHelper  # noqa: PLC0415
    except ImportError as exc:
        logger.debug("AppKit unavailable; Dock icon not refreshed: {}", exc)
        return

    def _apply() -> None:
        image = NSImage.alloc().initWithContentsOfFile_(str(png))
        if image is not None:
            NSApplication.sharedApplication().setApplicationIconImage_(image)

    AppHelper.callAfter(_apply)


def refresh_app_icon(*, enabled: bool | None = None, pet_id: str | None = None) -> Path:
    """Put the current choice on the open windows, the Dock and the tray.

    Blocking (it may draw the icon the first time); call it off the event
    loop. Returns the ``.ico`` now in use. Never raises.
    """
    ico = window_icon_path(enabled=enabled, pet_id=pet_id)
    try:
        if sys.platform == "win32":
            logger.debug("App icon {} applied to {} window(s)", ico.name, _refresh_windows(ico))
        elif sys.platform == "darwin":
            _refresh_dock(window_icon_png(enabled=enabled, pet_id=pet_id))
    except Exception as exc:  # noqa: BLE001  # broad-except: windows keep their icon; logged
        logger.warning("App icon could not be applied to the windows: {}", exc)
    with _listeners_lock:
        listeners = list(_listeners)
    for callback in listeners:
        try:
            callback()
        except Exception as exc:  # noqa: BLE001  # broad-except: one surface never stops the rest
            logger.warning("App icon listener failed: {}", exc)
    return ico
