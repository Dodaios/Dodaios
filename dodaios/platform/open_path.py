"""Cross-platform "open a file" / "reveal in folder" helpers (AD-5/AD-6 style).

Used by the Outputs view's native file actions (desktop-only). Each function is a
thin per-OS dispatch with a graceful no-op fallback when no display is present
(headless VPS), mirroring dodaios/plugins/tool/app_resolver.py. Import-cleanliness
(HN-7): only stdlib at module scope; no platform-only package imported here.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from urllib.parse import unquote, urlparse

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.platform import detect_platform
from dodaios.platform.capabilities import detect_capabilities

log = logging.getLogger(__name__)

# Windows ShellExecute error when a file extension has no default handler yet.
_WIN_ERROR_NO_ASSOCIATION = 1155
# Single-threaded apartment COM init flag required by SHOpenFolderAndSelectItems.
_COINIT_APARTMENTTHREADED = 0x2


def _clean_launch_env() -> dict[str, str] | None:
    """Return a child environment without ``ELECTRON_RUN_AS_NODE``, or None if clean."""
    if "ELECTRON_RUN_AS_NODE" not in os.environ:
        return None
    env = os.environ.copy()
    env.pop("ELECTRON_RUN_AS_NODE", None)
    return env


def _reveal_windows_shell(norm_path: str) -> bool:
    """Select *norm_path* in Explorer via ``SHOpenFolderAndSelectItems``.

    Handles spaces, commas and Unicode reliably and activates an already-open
    Explorer window for the folder instead of spawning a duplicate. Returns
    False off Windows or if the shell API declines (caller falls back to
    ``explorer /select,``).
    """
    if os.name != "nt":
        return False
    try:
        import ctypes  # noqa: PLC0415 — Windows-only shell helper

        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None
        shell32.ILCreateFromPathW.argtypes = [ctypes.c_wchar_p]
        shell32.ILCreateFromPathW.restype = ctypes.c_void_p
        shell32.SHOpenFolderAndSelectItems.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
        shell32.ILFree.argtypes = [ctypes.c_void_p]
        shell32.ILFree.restype = None

        hr_init = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        co_inited = hr_init in (0, 1)  # S_OK or S_FALSE
        try:
            pidl = shell32.ILCreateFromPathW(norm_path)
            if not pidl:
                return False
            try:
                return bool(shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0) == 0)
            finally:
                shell32.ILFree(pidl)
        finally:
            if co_inited:
                ole32.CoUninitialize()
    except (OSError, AttributeError) as exc:
        log.debug("reveal_in_folder: Win32 shell API failed for %s: %s", norm_path, exc)
        return False


def open_file(path: Path) -> bool:
    """Open *path* with the OS default application.

    Returns True if a launcher was invoked, False on a headless host (no display)
    or on a launch error. Never raises.
    """
    if not detect_capabilities().display_present:
        log.info("open_file: no display present — skipping %s", path)
        return False
    plat = detect_platform()
    try:
        if plat == "win32":
            norm = os.path.normpath(str(path))
            try:
                os.startfile(norm)  # noqa: S606
                return True
            except OSError as exc:
                if getattr(exc, "winerror", None) == _WIN_ERROR_NO_ASSOCIATION:
                    subprocess.Popen(  # noqa: S603
                        ["rundll32.exe", "shell32.dll,OpenAs_RunDLL", norm],
                        creationflags=NO_WINDOW_CREATIONFLAGS,
                        close_fds=True,
                    )
                    return True
                raise
        # The argv list never goes through a shell. A relative path that
        # starts with "-" is anchored with "./" so it is never read as an option.
        path_str = path.as_posix()
        if path_str.startswith("-"):
            path_str = f"./{path_str}"
        cmd = ["open", path_str] if plat == "darwin" else ["xdg-open", path_str]
        subprocess.Popen(  # noqa: S603
            cmd, creationflags=NO_WINDOW_CREATIONFLAGS, close_fds=True
        )
        return True
    except OSError as exc:
        log.warning("open_file failed for %s: %s", path, exc)
        return False


def reveal_in_folder(path: Path) -> bool:
    """Open the OS file manager with *path* selected/highlighted.

    Returns True if a launcher was invoked, False on a headless host. Never raises.
    On Linux there is no portable "select the file" verb, so the containing folder
    is opened. On Windows, ``SHOpenFolderAndSelectItems`` is preferred because it
    handles spaces, commas and Unicode cleanly and activates an existing window;
    ``explorer /select,`` remains as the fallback (its non-zero exit code is
    ignored because Explorer returns 1 even on success).
    """
    if not detect_capabilities().display_present:
        log.info("reveal_in_folder: no display present — skipping %s", path)
        return False
    plat = detect_platform()
    try:
        if plat == "win32":
            norm = os.path.normpath(str(path))
            if _reveal_windows_shell(norm):
                return True
            subprocess.Popen(  # noqa: S603
                ["explorer", "/select,", norm],
                creationflags=NO_WINDOW_CREATIONFLAGS,
                close_fds=True,
            )
            return True
        if plat == "darwin":
            subprocess.Popen(  # noqa: S603
                ["open", "-R", path.as_posix()],
                creationflags=NO_WINDOW_CREATIONFLAGS,
                close_fds=True,
            )
            return True
        subprocess.Popen(  # noqa: S603
            ["xdg-open", path.parent.as_posix()],
            creationflags=NO_WINDOW_CREATIONFLAGS,
            close_fds=True,
        )
        return True
    except OSError as exc:
        log.warning("reveal_in_folder failed for %s: %s", path, exc)
        return False


def open_file_with(file: Path, launch_kind: str, launch_value: str) -> bool:
    """Open *file* in a specific, already-resolved app. Returns True if launched.

    ``launch_kind``/``launch_value`` come from ``resolve_app_launch_target`` in
    the caller (so this module stays free of the plugins layer): ``executable``
    + absolute exe, ``open_a`` + macOS app display-name, ``xdg_open`` (Linux
    default handler), ``startfile`` + a Windows ``.lnk``/app. The file path is
    always passed as the launch argument.

    Unlike ``os.startfile(bare_name)`` — a silent ShellExecute no-op from the
    pythonw background process — every branch starts a real ``subprocess`` so a
    window actually appears. Returns False on a headless host, an unknown kind,
    or a launch error. Never raises (mirrors :func:`open_file`).
    """
    if not detect_capabilities().display_present:
        log.info("open_file_with: no display present — skipping %s", file)
        return False
    try:
        if launch_kind == "executable":
            # Direct exe + the file as its argument (VSCode, Sublime, a browser
            # exe, …). CREATE_NO_WINDOW only suppresses a console, never the GUI.
            env = _clean_launch_env()
            if env is not None:
                subprocess.Popen(  # noqa: S603
                    [launch_value, str(file)],
                    creationflags=NO_WINDOW_CREATIONFLAGS,
                    close_fds=True,
                    env=env,
                )
            else:
                subprocess.Popen(  # noqa: S603
                    [launch_value, str(file)],
                    creationflags=NO_WINDOW_CREATIONFLAGS,
                    close_fds=True,
                )
            return True
        if launch_kind == "open_a":
            # macOS: `open -a <AppName> <file>` resolves the .app by name.
            subprocess.Popen(  # noqa: S603
                ["open", "-a", launch_value, file.as_posix()],
                creationflags=NO_WINDOW_CREATIONFLAGS,
                close_fds=True,
            )
            return True
        if launch_kind == "xdg_open":
            # Linux fallback: hand the file to the desktop's default handler.
            subprocess.Popen(  # noqa: S603
                ["xdg-open", file.as_posix()],
                creationflags=NO_WINDOW_CREATIONFLAGS,
                close_fds=True,
            )
            return True
        if launch_kind == "startfile":
            # Windows .lnk/app launched with the file as an argument via `start`.
            # cmd.exe re-parses its own command line, and list2cmdline only
            # quotes arguments that contain spaces, so a file named
            # "a&calc.md" would have run a second command. Both paths are
            # double-quoted by hand (a Windows path cannot contain '"'; one
            # that does is refused) and the string reaches CreateProcess as is.
            file_str = str(file)
            if '"' in launch_value or '"' in file_str:
                log.warning("open_file_with: refusing a path containing a quote: %r", file_str)
                return False
            subprocess.Popen(  # noqa: S603
                f'cmd /c start "" "{launch_value}" "{file_str}"',
                creationflags=NO_WINDOW_CREATIONFLAGS,
                close_fds=True,
            )
            return True
        log.warning("open_file_with: unknown launch_kind %r", launch_kind)
        return False
    except OSError as exc:
        log.warning("open_file_with failed for %s (%s): %s", file, launch_value, exc)
        return False


# Standard install locations for mainstream browsers, relative to the Windows
# root dirs probed in _windows_browser_candidates. Edge ships on stock Win10/11,
# so in practice this list almost always yields a real browser exe to fall back to
# when the default association is broken/hijacked.
_WINDOWS_BROWSER_RELPATHS = (
    r"Google\Chrome\Application\chrome.exe",
    r"Microsoft\Edge\Application\msedge.exe",
    r"Mozilla Firefox\firefox.exe",
    r"BraveSoftware\Brave-Browser\Application\brave.exe",
)


def _parse_exe_from_shell_command(command: str) -> str | None:
    r"""Pull the executable path out of a Windows registry ``shell\open\command``.

    The value looks like ``"C:\...\chrome.exe" --user-data-dir=... %1`` (usually
    quoted). We want only the exe and deliberately drop any ``--user-data-dir`` /
    ``--profile-directory`` override: a hijacked default handler can point those
    at an isolated profile that no longer launches (the real-world failure this
    guards against). Returns the exe path or None.
    """
    command = (command or "").strip()
    if not command:
        return None
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end != -1 else None
    # Unquoted: take everything up to and including the first ``.exe`` *token* (so
    # an unquoted path containing spaces is still captured), but only when ``.exe``
    # ends a path segment — i.e. the next char is a separator/quote/end. This
    # avoids mis-splitting a directory that itself contains ``.exe``. Else the
    # first whitespace token.
    lowered = command.lower()
    start = 0
    while True:
        idx = lowered.find(".exe", start)
        if idx == -1:
            break
        tail = lowered[idx + 4 : idx + 5]
        if tail in ("", " ", '"', "\t"):
            return command[: idx + 4]
        start = idx + 4
    parts = command.split()
    return parts[0] if parts else None


def _windows_default_browser_exe() -> str | None:
    r"""Resolve the user's chosen default https-handler down to its ``.exe`` path.

    Honors the browser CHOICE (Chrome/Edge/Firefox/…) while ignoring a dead or
    hijacked ``--user-data-dir`` profile override. Returns an existing exe path or
    None on any registry/parse miss. Never raises.
    """
    try:
        import winreg
    except ImportError:  # Registry integration is optional outside Windows.
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\Shell\Associations"
            r"\UrlAssociations\https\UserChoice",
        ) as key:
            progid, _ = winreg.QueryValueEx(key, "ProgId")
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, rf"{progid}\shell\open\command"
        ) as key:
            command, _ = winreg.QueryValueEx(key, "")  # "" = the (Default) value
    except OSError:  # An absent registry association leaves no executable to open.
        return None
    exe = _parse_exe_from_shell_command(command)
    if exe and exe.lower().endswith(".exe") and Path(exe).exists():
        return exe
    return None


def _windows_browser_candidates() -> list[str]:
    r"""Ordered, existing browser exe paths: the user's default first, then the
    standard install locations of mainstream browsers (Chrome/Edge/Firefox/Brave).

    This is what lets the desktop shell ALWAYS reach a visible browser, even when
    the OS default association silently opens nothing — e.g. a tool repointed the
    default https handler at an isolated ``--user-data-dir`` profile that no longer
    starts, so every association-follow (rundll32/ShellExecute) is a no-op.
    """
    seen: set[str] = set()
    out: list[str] = []

    def _add(path: str | None) -> None:
        if not path:
            return
        norm = os.path.normcase(os.path.normpath(path))
        if norm in seen:
            return
        if Path(path).exists():
            seen.add(norm)
            out.append(path)

    _add(_windows_default_browser_exe())
    roots = [
        os.environ.get("PROGRAMFILES", r"C:\Program Files"),
        os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    for relpath in _WINDOWS_BROWSER_RELPATHS:
        for root in roots:
            if root:
                _add(str(Path(root) / relpath))
    return out


def _open_url_windows(url: str) -> bool:
    """Open *url* in a visible browser on Windows. See :func:`open_url`.

    Launches a real browser exe DIRECTLY (CreateProcess, URL as one argv — ``&``
    in OAuth URLs is safe), rather than following the OS file association via
    rundll32/ShellExecute. The association path is what silently fails when the
    default handler is hijacked to a dead profile; a direct exe launch lands the
    URL in the browser's normal, visible profile. Falls back across candidates and
    finally to ShellExecute. Returns True once a launcher is dispatched.
    """
    host = urlparse(url).hostname
    for exe in _windows_browser_candidates():
        try:
            subprocess.Popen(  # noqa: S603
                [exe, url], creationflags=NO_WINDOW_CREATIONFLAGS, close_fds=True
            )
            # Never log URL credentials, including one-time pairing fragments.
            log.info("open_url: launched %s -> %s", exe, host)
            log.debug("open_url: browser launch completed")
            return True
        except OSError as exc:
            log.warning("open_url: %s failed (%s); trying next candidate", exe, type(exc).__name__)
            continue
    # Last resort: hand the URL to the OS association. It may be a UWP handler with
    # no classic exe — but it is also the path that silently opens nothing for a
    # dead/hijacked association, so we cannot verify it actually opened a browser.
    try:
        os.startfile(url)  # noqa: S606
        log.warning(
            "open_url: no browser exe found; handed off to ShellExecute "
            "(cannot verify it opened) for %s", host,
        )
        return True  # best-effort; ShellExecute may open nothing for a dead handler
    except OSError as exc:
        log.warning("open_url: ShellExecute fallback failed for %s: %s", host, type(exc).__name__)
        return False


# Browser fallbacks for when the OS default opener (open / xdg-open) silently
# fails — the same robustness the Windows path has. macOS: app display-names for
# ``open -a``. Linux: browser executables probed on PATH.
_MACOS_BROWSER_APPS = (
    "Google Chrome",
    "Safari",
    "Firefox",
    "Microsoft Edge",
    "Brave Browser",
)
_LINUX_BROWSER_BINS = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "firefox",
    "brave-browser",
    "microsoft-edge",
    "x-www-browser",
    "sensible-browser",
)
# How long to wait for a quick-returning opener (open / xdg-open) before treating
# it as failed. These wrappers dispatch and return in well under a second.
_OPENER_TIMEOUT_S = 8


def _run_opener_checked(argv: list[str]) -> bool:
    """Run a quick-returning URL opener (``open`` / ``xdg-open`` / ``open -a``) and
    report success by its EXIT CODE. Unlike a fire-and-forget ``Popen`` — which
    cannot tell a real open from a silent no-op — these wrappers dispatch to the
    browser and return promptly, so a non-zero exit means no handler took the URL.
    Never raises.
    """
    try:
        proc = subprocess.run(  # noqa: S603
            argv,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            close_fds=True,
            timeout=_OPENER_TIMEOUT_S,
            capture_output=True,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("open_url: opener %r failed: %s", argv[0], type(exc).__name__)
        return False
    return proc.returncode == 0


def _open_url_macos(url: str) -> bool:
    """Open *url* on macOS: the default handler via ``open``, then explicit
    ``open -a <App>`` fallbacks if the default association is broken. See
    :func:`open_url`. Honest: returns False if nothing opened.
    """
    host = urlparse(url).hostname
    if _run_opener_checked(["open", url]):
        log.info("open_url: macOS launched default browser -> %s", host)
        log.debug("open_url: browser launch completed")
        return True
    for app in _MACOS_BROWSER_APPS:
        if _run_opener_checked(["open", "-a", app, url]):
            log.info("open_url: macOS opened via %s -> %s", app, host)
            return True
    log.warning("open_url: macOS found no browser to open %s", host)
    return False


def _open_url_linux(url: str) -> bool:
    """Open *url* on Linux: the default handler via ``xdg-open``, then a real
    browser binary probed on PATH if that fails (broken/absent xdg associations on
    a minimal desktop). See :func:`open_url`. Honest: returns False if nothing
    opened. The direct-binary launch is fire-and-forget (the browser keeps running)
    so it mirrors the Windows direct launch — success means the process started.
    """
    host = urlparse(url).hostname
    if _run_opener_checked(["xdg-open", url]):
        log.info("open_url: Linux launched default browser -> %s", host)
        log.debug("open_url: browser launch completed")
        return True
    for binname in _LINUX_BROWSER_BINS:
        exe = shutil.which(binname)
        if not exe:
            continue
        try:
            subprocess.Popen(  # noqa: S603
                [exe, url], creationflags=NO_WINDOW_CREATIONFLAGS, close_fds=True
            )
            log.info("open_url: Linux opened via %s -> %s", binname, host)
            return True
        except OSError as exc:
            log.warning("open_url: %s failed (%s); trying next", binname, type(exc).__name__)
            continue
    log.warning("open_url: Linux found no browser to open %s", host)
    return False


def open_url(url: str) -> bool:
    """Open *url* in the user's web browser. ``http``/``https`` only.

    The embedded desktop WebView2 cannot open external browser tabs (a
    ``window.open`` / ``target="_blank"`` is silently dropped), so the desktop
    shell routes OAuth-authorize and token-creation pages through this helper to
    reach the user's real browser. Mirrors :func:`open_file`: per-OS dispatch,
    gated on a present display, graceful False on a headless host / unsupported
    scheme / launch error. Never raises.

    On EVERY OS the dispatch is robust against a broken/hijacked default browser
    association: the platform opener is tried first (honoring the user's chosen
    browser), then a direct browser launch if that opener silently fails — Windows
    via a real exe (:func:`_open_url_windows`), macOS via ``open -a``
    (:func:`_open_url_macos`), Linux via a browser binary on PATH
    (:func:`_open_url_linux`). macOS/Linux detect the opener failure by its exit
    code; Windows bypasses the (unverifiable) association entirely.

    Scheme is validated to ``http``/``https`` so a hostile ``open_url`` payload
    (``file:``, ``javascript:``, an app protocol) can never be launched.
    """
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        log.warning("open_url: refusing non-http(s) scheme %r", parsed.scheme)
        return False
    if not detect_capabilities().display_present:
        log.info("open_url: no display present — skipping")
        return False
    plat = detect_platform()
    if plat == "win32":
        return _open_url_windows(url)
    if plat == "darwin":
        return _open_url_macos(url)
    return _open_url_linux(url)


# A chat link must never launch a program. Media, documents and folders open
# with the default app; these suffixes are programs, installers or scripts.
_REFUSED_CHAT_SUFFIXES = frozenset(
    {
        ".exe",
        ".bat",
        ".cmd",
        ".com",
        ".scr",
        ".pif",
        ".ps1",
        ".psc1",
        ".psm1",
        ".psd1",
        ".vbs",
        ".vbe",
        ".js",
        ".jse",
        ".wsf",
        ".wsh",
        ".wsc",
        ".msi",
        ".msp",
        ".mst",
        ".dll",
        ".cpl",
        ".jar",
        ".sh",
        ".bash",
        ".command",
        ".zsh",
        ".ksh",
        ".dmg",
        ".pkg",
        ".deb",
        ".rpm",
        ".appimage",
        ".lnk",
        ".scf",
        ".url",
        ".hta",
        ".reg",
        ".inf",
        ".app",
        ".apk",
        ".ipa",
        ".py",
        ".pyw",
        ".rb",
        ".pl",
        ".php",
        ".pyz",
        ".pyzw",
        ".pyc",
        ".msc",
        ".chm",
        ".application",
        ".appref-ms",
        ".settingcontent-ms",
        ".library-ms",
        ".search-ms",
        ".searchconnector-ms",
        ".diagcab",
        ".diagpkg",
        ".jnlp",
        ".rdp",
        ".iso",
        ".img",
        ".vhd",
        ".vhdx",
        ".docm",
        ".xlsm",
        ".pptm",
        ".dotm",
        ".xlam",
        ".ppam",
        ".gadget",
        ".msix",
        ".appx",
        ".appxbundle",
        ".msixbundle",
        ".cab",
        ".ws",
        ".sct",
        ".xbap",
        ".website",
        ".mht",
        ".mhtml",
        ".slk",
        ".iqy",
        ".wsb",
        ".theme",
        ".themepack",
        ".ade",
        ".adp",
        ".mde",
        ".accde",
        ".mda",
        ".ins",
        ".isp",
        ".job",
        ".xll",
        ".wll",
        ".vb",
        ".vbscript",
        ".ps1xml",
        ".ps2",
        ".ps2xml",
        ".psc2",
        ".cdxml",
        ".tool",
        ".terminal",
        ".scpt",
        ".scptd",
        ".applescript",
        ".workflow",
        ".action",
        ".desktop",
        ".run",
        ".bin",
        ".elf",
        ".out",
        ".csh",
        ".fish",
        ".appinstaller",
        ".appcontent-ms",
        ".grp",
        ".hlp",
        ".mpkg",
        ".msu",
        ".potm",
        ".ppkg",
        ".ppsm",
        ".shb",
        ".shs",
        ".sldm",
        ".xlsb",
        ".xltm",
    }
)

# Suffixes that mark a plain document or media file. On macOS and Linux an
# executable bit on one of these is a mode quirk (e.g. a USB stick), not a program.
_DOCUMENT_SUFFIXES = frozenset((
    ".txt .md .pdf .png .jpg .jpeg .gif .webp .bmp .svg .mp3 .wav .flac .ogg .m4a "
    ".mp4 .mkv .mov .avi .webm .doc .docx .xls .xlsx .ppt .pptx .odt .ods .odp .rtf "
    ".csv .json .xml .yaml .yml .html .htm .log .zip"
).split())


def is_program_like(path: Path) -> bool:
    """True when opening *path* with the default handler could run code.

    Covers a denylist of program, script, installer, bundle, and macro-document
    types, UNC network paths, every suffix in ``PATHEXT`` on Windows, and on
    macOS/Linux a regular file with an executable bit and no document-like
    suffix. Bundle directories (``.app``, ``.workflow``, ``.scptd``, ``.action``,
    ``.pkg``) are rejected before the plain-directory check.
    """
    raw = str(path)
    if raw.startswith(("\\\\", "//")):
        return True
    # As Windows reads a name: ``.bat`` is a batch file, and so is ``a.bat. ``.
    _, dot, ending = path.name.rstrip(". ").rpartition(".")
    suffix = f"{dot}{ending}".lower() if dot else ""
    if suffix in _REFUSED_CHAT_SUFFIXES or suffix in {".app", ".pkg"}:
        return True
    try:
        is_file = path.is_file()
        is_dir = path.is_dir()
    except OSError as exc:
        log.warning("is_program_like: cannot inspect %s (%s); treating it as a program", path, exc)
        return True  # Unreadable target: fail closed.
    if is_dir:
        return False
    if os.name == "nt":
        pathext = {e.strip().lower() for e in os.environ.get("PATHEXT", "").split(";") if e.strip()}
        return bool(suffix) and suffix in pathext
    if is_file and suffix not in _DOCUMENT_SUFFIXES:
        try:
            return os.access(path, os.X_OK)
        except OSError as exc:
            log.warning("is_program_like: cannot check %s (%s); treating as program", path, exc)
            return True
    return False


class ChatOpenRejected(ValueError):
    """The chat link is not a file or folder this computer should open."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _path_from_file_uri(value: str) -> str | None:
    """``file:///C:/x`` / ``file:///home/x`` → a native path, else None.

    A host other than empty or ``localhost`` is a network location and is
    refused. ``file://C:/x`` (the drive letter parsed as the host) is repaired.
    """
    parsed = urlparse(value)
    host = parsed.netloc
    path = unquote(parsed.path or "")
    if re.fullmatch(r"[A-Za-z]:", host):
        path = host + path
    elif host and host.lower() != "localhost":
        return None
    if re.match(r"^/[A-Za-z]:[\\/]", path):
        path = path[1:]
    return path or None


def chat_link_path(raw: str) -> str | None:
    """Absolute local path inside a chat link, or None when it is not one.

    Accepts a Windows drive path, a POSIX absolute path, a ``~/`` path, and a
    ``file:`` URI with no remote host. Relative paths, UNC shares and web URLs
    are not local opens. Does not check that the path exists.
    """
    text = raw.strip()
    if len(text) >= 2 and text[0] == "<" and text[-1] == ">":
        text = text[1:-1].strip()
    if not text or any(ch in text for ch in "\x00\r\n"):
        return None
    lowered = text.lower()
    if lowered.startswith(("http://", "https://", "javascript:", "data:", "mailto:")):
        return None
    if lowered.startswith("file:"):
        converted = _path_from_file_uri(text)
        if not converted:
            return None
        text = converted
    if text.startswith("\\\\") or text.startswith("//"):
        return None
    if re.match(r"^/[A-Za-z]:[\\/]", text):
        return text[1:]
    if text.startswith("~/") or text.startswith("~\\"):
        return text
    if re.match(r"^[A-Za-z]:[\\/]", text):
        return text
    if text.startswith("/") and text != "/api" and not text.startswith("/api/"):
        return text
    return None


def _relative_parts(raw: str) -> list[str] | None:
    """Share relative link validation between folder and file lookups."""
    text = raw.strip()
    if len(text) >= 2 and text[0] == "<" and text[-1] == ">":
        text = text[1:-1].strip()
    if not text or any(ch in text for ch in "\x00\r\n"):
        return None
    lowered = text.lower()
    if lowered.startswith(("http://", "https://", "javascript:", "data:", "mailto:", "file:")):
        return None
    if text.startswith(("\\\\", "//", "~/")) or re.match(r"^[A-Za-z]:[\\/]", text):
        return None
    parts = [part for part in text.replace("\\", "/").split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return parts


def _relative_file_name(raw: str) -> Path | None:
    """``notes.md`` or ``shots/photo.png``, never a path that climbs upward."""
    parts = _relative_parts(raw)
    if parts is None:
        return None
    suffix = Path(parts[-1]).suffix
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,12}", suffix):
        return None
    return Path(*parts)


def _find_named_file(raw: str, roots: tuple[Path, ...]) -> Path | None:
    """Look up a relative link only at its exact location under approved roots."""
    from dodaios.platform.approved_paths import approved_path

    relative = _relative_file_name(raw)
    if relative is None:
        return None
    found = set()
    for root in roots:
        candidate = approved_path(root / relative, (root,))
        if candidate is not None and candidate.is_file():
            found.add(candidate)
    # An ambiguous bare name must not open another project's copy.
    return next(iter(found)) if len(found) == 1 else None


_LOCATION_SUFFIX = re.compile(
    r"(?:#L[1-9]\d*(?:C[1-9]\d*|-L?[1-9]\d*)?|:[1-9]\d*(?::[1-9]\d*|-[1-9]\d*)?|\([1-9]\d*(?:,[1-9]\d*)?\))$"
)


def _strip_location_suffix(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text[0] == "<" and text[-1] == ">":
        inner = _LOCATION_SUFFIX.sub("", text[1:-1].strip())
        return f"<{inner}>" if inner else text
    return _LOCATION_SUFFIX.sub("", text)


def _strip_repeated_folder(target: str, folder: Path) -> str | None:
    """``Dodaios/docs/x.md`` named from ``.../Dodaios`` becomes ``docs/x.md``."""
    parts = target.split("/")
    folder_parts = [p for p in str(folder).replace("\\", "/").split("/") if p]
    case_insensitive = os.name == "nt" or bool(re.match(r"^[A-Za-z]:", str(folder)))
    fold = (lambda s: s.lower()) if case_insensitive else (lambda s: s)
    for count in range(min(len(folder_parts), len(parts) - 1), 0, -1):
        tail = folder_parts[-count:]
        if all(fold(a) == fold(b) for a, b in zip(tail, parts[:count], strict=True)):
            rest = "/".join(parts[count:])
            return rest or None
    return None


def _folders_ending_with(
    tail: str, file_entries: Sequence[str], dir_entries: Sequence[str]
) -> list[str]:
    found: set[str] = set()
    inner = f"/{tail}/"
    for entry in dir_entries:
        if entry == tail or entry.endswith(f"/{tail}"):
            found.add(entry)
    for file_path in file_entries:
        if file_path.startswith(f"{tail}/"):
            found.add(tail)
        start = 0
        while True:
            idx = file_path.find(inner, start)
            if idx < 0:
                break
            found.add(file_path[: idx + len(inner) - 1])
            start = idx + 1
    if found:
        return sorted(found)
    # Case-insensitive fallback when no exact-case folder matched.
    tail_low = tail.lower()
    inner_low = f"/{tail_low}/"
    for entry in dir_entries:
        entry_low = entry.lower()
        if entry_low == tail_low or entry_low.endswith(f"/{tail_low}"):
            found.add(entry)
    for file_path in file_entries:
        file_low = file_path.lower()
        if file_low.startswith(f"{tail_low}/"):
            found.add(file_path[: len(tail)])
        start = 0
        while True:
            idx = file_low.find(inner_low, start)
            if idx < 0:
                break
            found.add(file_path[: idx + len(inner_low) - 1])
            start = idx + 1
    return sorted(found)


def _partition_project_entries(entries: Sequence[str]) -> tuple[list[str], list[str]]:
    file_entries: list[str] = []
    dir_entries: list[str] = []
    for raw_entry in entries:
        entry = raw_entry.strip().replace("\\", "/")
        if not entry:
            continue
        if entry.endswith("/"):
            stripped_dir = entry.rstrip("/")
            if stripped_dir:
                dir_entries.append(stripped_dir)
        else:
            file_entries.append(entry)
    return file_entries, dir_entries


def _unique_or_none(matches: Sequence[str]) -> str | None:
    return matches[0] if len(matches) == 1 else None


def _match_unique_basename(target: str, file_entries: Sequence[str]) -> str | None:
    exact = [f for f in file_entries if f.rsplit("/", 1)[-1] == target]
    if exact:
        return _unique_or_none(exact)
    target_low = target.lower()
    loose = [f for f in file_entries if f.rsplit("/", 1)[-1].lower() == target_low]
    return _unique_or_none(loose) if loose else None


def _match_unique_suffix(target: str, file_entries: Sequence[str]) -> str | None:
    hits = [f for f in file_entries if f == target or f.endswith(f"/{target}")]
    if hits:
        return _unique_or_none(hits)
    target_low = target.lower()
    loose = [
        f
        for f in file_entries
        if f.lower() == target_low or f.lower().endswith(f"/{target_low}")
    ]
    return _unique_or_none(loose) if loose else None


def _match_stripped_prefix(
    target: str,
    folder: Path,
    file_entries: Sequence[str],
    dir_entries: Sequence[str],
    *,
    wants_folder: bool,
) -> str | None:
    stripped = _strip_repeated_folder(target, folder)
    if not stripped:
        return None
    if not wants_folder and stripped in file_entries:
        return stripped
    if stripped in dir_entries or any(f.startswith(f"{stripped}/") for f in file_entries):
        return stripped
    return None


def match_project_path(written: str, folder: Path, entries: Sequence[str]) -> str | None:
    """Resolve a shortened or bare relative path against project entries.

    Mirrors ``projectPathMatch.ts`` so right-click file actions (Show in
    Explorer, Open, Open in VS Code/Cursor, Copy path) resolve the same nested
    files as clicking to open in the built-in editor. Returns ``None`` when
    zero or multiple candidates fit — never guesses between ambiguous files.
    """
    clean = written.strip().replace("\\", "/")
    if (
        not clean
        or clean.startswith("/")
        or re.match(r"^[A-Za-z]:/", clean)
        or re.match(r"^(?:\.{1,2}|~)(?:/|$)", clean)
    ):
        return None
    wants_folder = clean.endswith("/")
    target = clean.rstrip("/")
    if not target:
        return None

    file_entries, dir_entries = _partition_project_entries(entries)
    if "/" not in target:
        if not wants_folder:
            matched_file = _match_unique_basename(target, file_entries)
            if matched_file is not None:
                return matched_file
        return _unique_or_none(_folders_ending_with(target, file_entries, dir_entries))

    prefixed = _match_stripped_prefix(
        target, folder, file_entries, dir_entries, wants_folder=wants_folder
    )
    if prefixed is not None:
        return prefixed
    if not wants_folder:
        matched_suffix = _match_unique_suffix(target, file_entries)
        if matched_suffix is not None:
            return matched_suffix
    return _unique_or_none(_folders_ending_with(target, file_entries, dir_entries))


def _user_file_roots() -> list[Path]:
    """Folders a bare filename from chat may be found in."""
    home = Path.home()
    roots: list[Path] = []
    for name in ("Downloads", "Desktop", "Documents"):
        folder = home / name
        if folder.is_dir():
            roots.append(folder)
    return roots


def _inside(root: Path, candidate: Path) -> bool:
    try:
        resolved_root = root.resolve()
        resolved = candidate.resolve()
    except OSError:  # Unresolvable candidates fail the containment check closed.
        return False
    return resolved == resolved_root or resolved_root in resolved.parents


def _find_in_user_folders(raw: str) -> Path | None:
    """Newest file of this name under Downloads, Desktop or Documents."""
    relative = _relative_file_name(raw)
    if relative is None:
        return None
    names = [relative]
    if len(relative.parts) > 1:
        names.append(Path(relative.name))
    found: list[Path] = []
    for root in _user_file_roots():
        for name in names:
            candidate = root / name
            if _inside(root, candidate) and candidate.is_file():
                found.append(candidate)
    if not found:
        return None
    found.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    return found[0]


def _existing_absolute(native: str) -> Path | None:
    """Resolve an absolute local path, or None when it is not on this computer."""
    if native.startswith("~"):
        native = str(Path(native).expanduser())
    drive = re.match(r"^[A-Za-z]:[\\/]", native) is not None
    if drive and os.name != "nt":
        return None
    path = Path(native)
    if not path.is_absolute():
        return None
    try:
        target = path.resolve()
    except OSError:  # An unresolvable target is not an openable local path.
        return None
    if target.exists() and (target.is_file() or target.is_dir()):
        return target
    return None


def _granted(raw: str | Path, roots: tuple[Path, ...] | None) -> Path | None:
    """*raw* inside the approved *roots*; any local path when no roots are set."""
    from dodaios.platform.approved_paths import approved_path

    return _existing_absolute(str(raw)) if roots is None else approved_path(raw, roots)


def _existing_in_cwd(raw: str, cwd: str, roots: tuple[Path, ...] | None) -> Path | None:
    """A working directory narrows a grant and cannot create one."""
    from dodaios.platform.approved_paths import approved_path

    local = chat_link_path(cwd)
    parts = _relative_parts(raw)
    if local is None or parts is None:
        return None
    base = _granted(local, roots)
    if base is None or not base.is_dir():
        return None
    return approved_path(base.joinpath(*parts), (base,))


def _lookup_in_cwd(
    raw: str,
    cwd: str,
    roots: tuple[Path, ...] | None,
    project_lookup: Callable[[Path, str], Sequence[str]],
) -> Path | None:
    """Resolve a bare or shortened project path inside an approved *cwd*."""
    from dodaios.platform.approved_paths import approved_path

    local = chat_link_path(cwd)
    parts = _relative_parts(raw)
    if local is None or parts is None:
        return None
    base = _granted(local, roots)
    if base is None or not base.is_dir():
        return None
    entries = project_lookup(base, parts[-1])
    matched = match_project_path(raw, base, entries)
    if not matched:
        return None
    matched_parts = _relative_parts(matched)
    if matched_parts is None:
        return None
    return approved_path(base.joinpath(*matched_parts), (base,))


def _resolve_chat_target(
    raw: str,
    *,
    roots: tuple[Path, ...] | None,
    cwd: str | None,
    folders: Sequence[str] | None,
    project_lookup: Callable[[Path, str], Sequence[str]] | None,
) -> Path | None:
    native = chat_link_path(raw)
    if native is not None:
        target = _granted(native, roots)
        if target is None and roots is None:
            return _find_in_user_folders(Path(native).name)
        return target
    if cwd:
        target = _existing_in_cwd(raw, cwd, roots)
        if target is not None:
            return target
    for folder in folders or ():
        target = _existing_in_cwd(raw, folder, roots)
        if target is not None:
            return target
    if cwd and project_lookup is not None:
        target = _lookup_in_cwd(raw, cwd, roots, project_lookup)
        if target is not None:
            return target
    if roots is None:
        return _find_in_user_folders(raw)
    return None if cwd else _find_named_file(raw, roots)


def prepare_chat_open(
    raw: str,
    cwd: str | None = None,
    *,
    roots: tuple[Path, ...] | None = None,
    folders: Sequence[str] | None = None,
    project_lookup: Callable[[Path, str], Sequence[str]] | None = None,
    allow_programs: bool = False,
) -> Path:
    """Open the file or folder a chat link names.

    Without *roots* a full path opens that exact file wherever it lies on this
    computer, and a bare name is also looked up in Downloads, Desktop and
    Documents. With *roots* only approved folders count and an absolute link
    never falls back to another folder. Relative links resolve
    inside *cwd* (directly, via any approved *folders* named in the answer, or
    via *project_lookup* inside *cwd* when unique). A missing or unapproved
    path has the same response, so probing the route cannot reveal its
    existence. The program exception for reveal and editors never overrides
    folder access.
    """
    candidates = [raw]
    stripped = _strip_location_suffix(raw)
    if stripped and stripped != raw.strip():
        candidates.append(stripped)

    if not cwd and not folders and all(
        chat_link_path(c) is None and _relative_file_name(c) is None for c in candidates
    ):
        raise ChatOpenRejected("not-a-local-path")

    target: Path | None = None
    for candidate in candidates:
        target = _resolve_chat_target(
            candidate,
            roots=roots,
            cwd=cwd,
            folders=folders,
            project_lookup=project_lookup,
        )
        if target is not None:
            break
    if target is None:
        raise ChatOpenRejected("not-found")
    if not allow_programs and is_program_like(target):
        raise ChatOpenRejected("refused-program")
    return target


# --- One local HTML file into a web browser ---------------------------------
#
# Separate from ``open_url`` on purpose: that one stays limited to web addresses,
# so a crafted address can never launch a local file. This path takes a file
# that was checked here, and never follows the system's file association, which
# for ``.html`` may be a text or code editor.

_HTML_SUFFIXES = frozenset({".html", ".htm"})
_DRIVE_REMOTE = 4  # GetDriveTypeW
_LINUX_CHROME_BINS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")


class HtmlOpenRejected(ValueError):
    """The file is not a local HTML page: not-found, not-html or network-file."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _is_share_path(path: Path) -> bool:
    raw = str(path).replace("\\", "/")
    if raw.upper().startswith("//?/") and not raw.upper().startswith("//?/UNC/"):
        return False  # The long-path form of a local drive.
    return raw.startswith("//")


def _on_network_drive(path: Path) -> bool:
    """True for a Windows drive letter that is mapped to another machine."""
    if os.name != "nt":
        return False
    drive = path.drive.removeprefix("\\?\\")
    if not re.fullmatch(r"[A-Za-z]:", drive):
        return False
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == _DRIVE_REMOTE


def prepare_html_open(path: Path) -> Path:
    """The real file behind *path*, if it is a local HTML page.

    Links in the file system are followed before the kind is judged, so a link
    named ``report.html`` that points at a program is refused. A share path is
    refused before anything touches it.
    """
    if _is_share_path(path):
        raise HtmlOpenRejected("network-file")
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise HtmlOpenRejected("not-found") from exc
    if _is_share_path(resolved) or _on_network_drive(resolved):
        raise HtmlOpenRejected("network-file")
    if resolved.suffix.lower() not in _HTML_SUFFIXES or not resolved.is_file():
        raise HtmlOpenRejected("not-html")
    return resolved


def _launch_browser(argv: list[str]) -> bool:
    try:
        subprocess.Popen(  # noqa: S603
            argv, creationflags=NO_WINDOW_CREATIONFLAGS, close_fds=True
        )
        return True
    except OSError as exc:
        log.warning("open_html: %s failed (%s)", argv[0], type(exc).__name__)
        return False


def _open_html_windows(url: str) -> str:
    candidates = _windows_browser_candidates()
    # Chrome first; the rest keeps the default browser at the head.
    ordered = sorted(candidates, key=lambda exe: not exe.lower().endswith("chrome.exe"))
    for exe in ordered:
        if _launch_browser([exe, url]):
            return "chrome" if exe.lower().endswith("chrome.exe") else "default"
    return "none"


def _open_html_macos(url: str) -> str:
    for app in _MACOS_BROWSER_APPS:
        if _run_opener_checked(["open", "-a", app, url]):
            return "chrome" if app == "Google Chrome" else "default"
    return "none"


def _linux_default_browser_entry() -> str | None:
    """The desktop entry of the default web browser, e.g. ``firefox.desktop``."""
    tool = shutil.which("xdg-settings")
    if not tool:
        return None
    try:
        proc = subprocess.run(  # noqa: S603
            [tool, "get", "default-web-browser"],
            creationflags=NO_WINDOW_CREATIONFLAGS,
            close_fds=True,
            timeout=_OPENER_TIMEOUT_S,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("open_html: no default browser answer (%s)", type(exc).__name__)
        return None
    entry = (proc.stdout or "").strip()
    return entry if proc.returncode == 0 and entry.endswith(".desktop") else None


def _open_html_linux(url: str) -> str:
    for name in _LINUX_CHROME_BINS:
        exe = shutil.which(name)
        if exe and _launch_browser([exe, url]):
            return "chrome"
    entry, launcher = _linux_default_browser_entry(), shutil.which("gtk-launch")
    if entry and launcher and _run_opener_checked([launcher, entry, url]):
        return "default"
    # Graphical browsers only: a terminal one has no window to show.
    for name in ("firefox", "brave-browser", "microsoft-edge", "x-www-browser"):
        exe = shutil.which(name)
        if exe and _launch_browser([exe, url]):
            return "default"
    return "none"


def open_html_in_browser(path: Path) -> str:
    """Show a checked HTML file in Google Chrome, else another web browser.

    *path* comes from :func:`prepare_html_open`. Returns ``"chrome"``,
    ``"default"`` (another browser took it) or ``"none"``. Never raises.
    """
    if not detect_capabilities().display_present:
        log.info("open_html: no display present — skipping")
        return "none"
    url = path.as_uri()
    plat = detect_platform()
    if plat == "win32":
        taken = _open_html_windows(url)
    elif plat == "darwin":
        taken = _open_html_macos(url)
    else:
        taken = _open_html_linux(url)
    log.info("open_html: browser=%s", taken)
    return taken


__all__ = [
    "ChatOpenRejected",
    "HtmlOpenRejected",
    "chat_link_path",
    "is_program_like",
    "match_project_path",
    "open_file",
    "open_file_with",
    "open_html_in_browser",
    "open_url",
    "prepare_chat_open",
    "prepare_html_open",
    "reveal_in_folder",
]
