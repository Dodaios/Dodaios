"""The operating system's own notification: a Windows toast first.

``show()`` is synchronous and may block for a moment (a subprocess spawn);
callers on the event loop run it in a thread. It never raises: the result says
what happened.

* Windows: PowerShell drives the native Windows Runtime toast API
  (``Windows.UI.Notifications.ToastNotificationManager``). When ``on_click``
  is supplied, a background watcher listens for the toast's ``Activated``
  event and invokes the callback on click.
* macOS: ``osascript`` ``display notification``; no click callback.
* Linux: ``notify-send`` when installed; no click callback.
* Anything else, or a headless machine: ``unsupported``.

The text is the whole notification: nothing here plays a sound of its own or
speaks (the assistant never speaks uncalled).
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Final

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

#: Longest title and body the system is handed; the rest stays in the app.
TITLE_CHARS: Final[int] = 64
BODY_CHARS: Final[int] = 240
#: Seconds a Windows toast stays before it closes on its own.
TOAST_SECONDS: Final[int] = 8
#: Marker printed by the PowerShell toast helper when the user clicks the toast.
_CLICK_SENTINEL: Final[str] = "CLICKED"

#: ``show()`` results.
SHOWN: Final[str] = "shown"
SHOWN_NO_CLICK: Final[str] = "shown_no_click"
UNSUPPORTED: Final[str] = "unsupported"
FAILED: Final[str] = "failed"

ClickFn = Callable[[], None]


def _trim(text: str, limit: int) -> str:
    one_line = " ".join(str(text or "").split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"


def app_icon() -> Path | None:
    """The app's ``.ico`` for the toast, when the repo or bundle ships one."""
    try:
        from dodaios.desktop_shell.icon_utils import project_icon_path

        path = Path(project_icon_path())
        return path if path.is_file() and path.suffix.lower() == ".ico" else None
    except Exception:  # noqa: BLE001 — the icon is cosmetic; the toast shows without it
        return None


def show(title: str, body: str, *, on_click: ClickFn | None = None) -> str:
    """Show one notification; returns one of the result constants."""
    title, body = _trim(title, TITLE_CHARS), _trim(body, BODY_CHARS)
    if not title and not body:
        return FAILED
    platform = sys.platform
    try:
        if platform == "win32":
            return _windows(title, body, on_click)
        if platform == "darwin":
            return _macos(title, body)
        return _linux(title, body)
    except Exception:  # noqa: BLE001 — a notification must never take the caller down
        log.warning("notify: desktop notification failed", exc_info=True)
        return FAILED


# ----------------------------------------------------------------- windows


def _windows(title: str, body: str, on_click: ClickFn | None) -> str:
    return _windows_powershell(title, body, on_click)


def _ps_quote(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "''")


def powershell_toast_script(
    title: str,
    body: str,
    *,
    wait_for_click: bool = False,
    timeout_s: int = TOAST_SECONDS,
    icon_path: Path | None = None,
) -> str:
    """PowerShell that shows a Windows Runtime toast (optionally awaiting a click)."""
    logo_xml = ""
    if icon_path is not None:
        logo_xml = f'<image placement="appLogoOverride" src="{_ps_quote(icon_path.as_uri())}"/>'
    base = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
        "ContentType = WindowsRuntime] | Out-Null; "
        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
        '$xml.LoadXml(\'<toast><visual><binding template="ToastGeneric">'
        f"{logo_xml}<text>{_ps_quote(title)}</text><text>{_ps_quote(body)}</text>"
        '</binding></visual><audio silent="true"/></toast>\'); '
        "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml; "
    )
    if not wait_for_click:
        return (
            base
            + "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
            "'Dodaios').Show($toast)"
        )
    wait_timeout = max(1, int(timeout_s))
    return (
        base
        + "Register-ObjectEvent -InputObject $toast -EventName Activated "
        "-SourceIdentifier 'DodaiosToastClicked' | Out-Null; "
        "Register-ObjectEvent -InputObject $toast -EventName Dismissed "
        "-SourceIdentifier 'DodaiosToastDismissed' | Out-Null; "
        "Register-ObjectEvent -InputObject $toast -EventName Failed "
        "-SourceIdentifier 'DodaiosToastFailed' | Out-Null; "
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'Dodaios').Show($toast); "
        f"$hit = Wait-Event -Timeout {wait_timeout}; "
        f"if ($hit -and $hit.SourceIdentifier -eq 'DodaiosToastClicked') "
        f"{{ Write-Output '{_CLICK_SENTINEL}' }}"
    )


def _watch_toast_click(proc: subprocess.Popen[str], on_click: ClickFn) -> None:
    """Wait in a daemon thread for the Windows toast helper to report a click."""
    try:
        stdout, _ = proc.communicate(timeout=TOAST_SECONDS + 5)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            log.debug("notify: toast helper did not exit after kill")
        return
    except OSError:
        log.debug("notify: toast watcher read failed", exc_info=True)
        return
    if _CLICK_SENTINEL not in (stdout or "").splitlines():
        return
    try:
        on_click()
    except Exception:  # noqa: BLE001 — a click handler fault must not kill the watcher thread
        log.warning("notify: click handler failed", exc_info=True)


def _windows_powershell(title: str, body: str, on_click: ClickFn | None = None) -> str:
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        return UNSUPPORTED
    script = powershell_toast_script(
        title,
        body,
        wait_for_click=on_click is not None,
        timeout_s=TOAST_SECONDS,
        icon_path=app_icon(),
    )
    cmd = [
        exe,
        "-NoProfile",
        "-NonInteractive",
        "-WindowStyle",
        "Hidden",
        "-Command",
        script,
    ]
    if on_click is None:
        subprocess.Popen(  # noqa: S603 — fixed executable, text passed as one argument
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        return SHOWN_NO_CLICK
    proc = subprocess.Popen(  # noqa: S603 — fixed executable, text passed as one argument
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    threading.Thread(
        target=_watch_toast_click,
        args=(proc, on_click),
        name="dodaios-toast-click",
        daemon=True,
    ).start()
    return SHOWN


# ------------------------------------------------------------- macos, linux


def _osa_quote(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _macos(title: str, body: str) -> str:
    exe = shutil.which("osascript")
    if not exe:
        return UNSUPPORTED
    script = f'display notification "{_osa_quote(body)}" with title "{_osa_quote(title)}"'
    subprocess.Popen(  # noqa: S603 — fixed executable, text passed as one argument
        [exe, "-e", script],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return SHOWN_NO_CLICK


def _linux(title: str, body: str) -> str:
    exe = shutil.which("notify-send")
    if not exe:
        return UNSUPPORTED
    subprocess.Popen(  # noqa: S603 — fixed executable, text passed as arguments
        [exe, "--app-name=Dodaios", "--", title, body],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return SHOWN_NO_CLICK


__all__ = [
    "BODY_CHARS",
    "FAILED",
    "SHOWN",
    "SHOWN_NO_CLICK",
    "TITLE_CHARS",
    "UNSUPPORTED",
    "app_icon",
    "powershell_toast_script",
    "show",
]
