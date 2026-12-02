"""The app-icon helpers moved to :mod:`dodaios.desktop_shell.icon_utils`.

This module only re-exports the same objects, so every existing import keeps
working. Packages below ``dodaios.ui`` import from the new place.
"""

from __future__ import annotations

from dodaios.desktop_shell.icon_utils import (
    APP_DISPLAY_NAME,
    APP_USER_MODEL_ID,
    BRANDED_LAUNCHER_EXE_NAME,
    LEGACY_BRANDED_LAUNCHER_EXE_NAMES,
    LEGACY_LINUX_DESKTOP_ENTRY_NAMES,
    LEGACY_START_MENU_SHORTCUT_NAMES,
    LINUX_DESKTOP_ENTRY_NAME,
    LINUX_WM_CLASS,
    START_MENU_SHORTCUT_NAME,
    WINDOWS_APP_DISPLAY_NAME,
    apply_macos_dock_icon,
    apply_tk_window_icon,
    ensure_branded_launcher_exe,
    ensure_desktop_shortcut,
    ensure_linux_desktop_entry,
    ensure_start_menu_shortcut,
    ensure_windows_app_identity,
    heal_running_relocated_copy,
    load_ico_as_pil_image,
    maybe_reexec_through_branded_launcher,
    pin_linux_wm_class,
    project_icon_path,
    register_windows_app_user_model_id,
    repair_taskbar_pins,
    set_window_icon_by_hwnd,
    set_window_icon_by_title,
    set_window_icon_for_pid,
    set_window_relaunch_properties,
)

__all__ = [
    "APP_DISPLAY_NAME",
    "APP_USER_MODEL_ID",
    "BRANDED_LAUNCHER_EXE_NAME",
    "LEGACY_BRANDED_LAUNCHER_EXE_NAMES",
    "LEGACY_LINUX_DESKTOP_ENTRY_NAMES",
    "LEGACY_START_MENU_SHORTCUT_NAMES",
    "LINUX_DESKTOP_ENTRY_NAME",
    "LINUX_WM_CLASS",
    "START_MENU_SHORTCUT_NAME",
    "WINDOWS_APP_DISPLAY_NAME",
    "apply_macos_dock_icon",
    "apply_tk_window_icon",
    "ensure_branded_launcher_exe",
    "ensure_desktop_shortcut",
    "ensure_linux_desktop_entry",
    "ensure_start_menu_shortcut",
    "ensure_windows_app_identity",
    "heal_running_relocated_copy",
    "load_ico_as_pil_image",
    "maybe_reexec_through_branded_launcher",
    "pin_linux_wm_class",
    "project_icon_path",
    "register_windows_app_user_model_id",
    "repair_taskbar_pins",
    "set_window_icon_by_hwnd",
    "set_window_icon_by_title",
    "set_window_icon_for_pid",
    "set_window_relaunch_properties",
]
