"""open_app tool: opens an application, file, or URL on this computer.

Risk tier: monitor — emits a toast notification but runs without approval.

Plausibility check (2026-04-24): before the OS call, app_name is vetted
against a regex + whitelist/PATH/OS-app-registry. Blocks STT hallucinations
like "WDR mediagroup GmbH im Auftrag des WDR, 2020" that would otherwise
land directly in os.startfile.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
from typing import Any

from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.platform import detect_platform, window_state
from dodaios.platform.chromium_profile import (
    chrome_profile_launch_args,
    extract_profile_directory_arg,
    is_chrome_exe,
)
from dodaios.platform.open_path import (
    configured_chrome_profile,
    open_url,
    windows_default_browser_profile,
)
from dodaios.plugins.tool.app_resolver import (
    _resolve_via_start_menu,
    desktop_entry_exists,
    launch_services_can_open,
    resolve_app_launch_target,
)

# Apps for which a second window is normal/expected — never short-circuit these
# to "already running -> focus"; the user almost always wants a fresh instance.
logger = logging.getLogger(__name__)

_MULTI_INSTANCE_APPS: frozenset[str] = frozenset({
    "explorer", "cmd", "powershell", "pwsh", "wt", "windowsterminal",
    "terminal", "conhost", "gnome-terminal", "konsole", "xterm",
})

# Known apps + common aliases. Covers ~95% of voice commands;
# exotic apps go through PATH resolution or an explicit path.
#
# The whitelist is platform-conditional (AD-15): it keeps the anti-STT-
# hallucination gate intact with the correct per-OS names. The plausibility
# gate (``_is_plausible_app_name``), the regexes, and the PATH/URL/path escape
# hatches are reused verbatim — only the active set swaps by platform.
_KNOWN_APPS_WIN: frozenset[str] = frozenset({
    # System
    "notepad", "calc", "calculator", "explorer", "cmd", "powershell",
    "pwsh", "wt", "windowsterminal", "terminal", "regedit", "msinfo32",
    "taskmgr", "control", "settings",
    # Browser
    "chrome", "firefox", "edge", "msedge", "brave", "opera", "vivaldi",
    # Dev
    "code", "vscode", "pycharm", "idea", "webstorm", "clion", "rider",
    "cursor", "windsurf", "zed",
    # Communication
    "outlook", "teams", "slack", "discord", "telegram", "whatsapp", "signal",
    "zoom", "skype",
    # Media
    "spotify", "vlc", "mpv", "potplayer", "obs", "obs64",
    # Office
    "word", "excel", "powerpoint", "onenote", "winword", "excel.exe",
    # Graphics
    "mspaint", "paint", "photoshop", "illustrator", "figma", "gimp", "inkscape",
    # Gaming / Misc
    "steam", "epicgameslauncher", "battle.net", "blender",
    # Built-in Windows Store / UWP apps (launched via a protocol URI by the
    # resolver, see app_resolver._UWP_PROTOCOLS). Whitelisted so the
    # plausibility gate does not reject them as "not found" (live 2026-06-22).
    "microsoft store", "windows store", "store",
    # Jarvis itself
    "jarvis",
})

_KNOWN_APPS_DARWIN: frozenset[str] = frozenset({
    # System (launched via `open -a <AppName>`)
    "finder", "terminal", "iterm", "calculator", "calc", "preview",
    "system settings", "system preferences", "activity monitor",
    "textedit", "notes", "reminders",
    # Browser
    "safari", "chrome", "firefox", "brave", "edge", "opera", "vivaldi", "arc",
    # Dev
    "code", "vscode", "pycharm", "idea", "webstorm", "clion", "rider",
    "cursor", "windsurf", "zed", "xcode",
    # Communication
    "mail", "messages", "facetime", "teams", "slack", "discord", "telegram",
    "whatsapp", "signal", "zoom", "skype",
    # Media
    "music", "spotify", "vlc", "mpv", "quicktime player", "obs",
    # Office
    "pages", "numbers", "keynote", "word", "excel", "powerpoint", "onenote",
    # Graphics
    "photos", "photoshop", "illustrator", "figma", "gimp", "inkscape",
    # Misc
    "steam", "blender",
    # Jarvis itself
    "jarvis",
})

_KNOWN_APPS_LINUX: frozenset[str] = frozenset({
    # System
    "nautilus", "files", "gnome-terminal", "konsole", "xterm", "terminal",
    "gnome-calculator", "kcalc", "calc", "calculator", "gedit", "kate",
    "gnome-control-center", "settings", "gnome-system-monitor",
    # Browser
    "firefox", "chromium", "chromium-browser", "chrome", "google-chrome",
    "brave", "brave-browser", "opera", "vivaldi", "epiphany",
    # Dev
    "code", "vscode", "pycharm", "idea", "webstorm", "clion", "rider",
    "cursor", "windsurf", "zed",
    # Communication
    "thunderbird", "evolution", "teams", "slack", "discord", "telegram",
    "telegram-desktop", "signal", "signal-desktop", "zoom", "skype",
    # Media
    "rhythmbox", "spotify", "vlc", "mpv", "totem", "obs",
    # Office
    "libreoffice", "libreoffice-writer", "libreoffice-calc",
    "libreoffice-impress", "onlyoffice",
    # Graphics
    "eog", "gimp", "inkscape", "krita", "blender",
    # Misc
    "steam", "nautilus-desktop",
    # Jarvis itself
    "jarvis",
})


def _select_known_apps() -> frozenset[str]:
    """Return the active app whitelist for this platform (AD-15)."""
    plat = detect_platform()
    if plat == "win32":
        return _KNOWN_APPS_WIN
    if plat == "darwin":
        return _KNOWN_APPS_DARWIN
    return _KNOWN_APPS_LINUX


# Module attribute resolvable on every OS (acceptance: `from
# dodaios.plugins.tool.open_app import KNOWN_APPS`).
KNOWN_APPS: frozenset[str] = _select_known_apps()

# Regex against obviously broken app_names:
# - max 60 characters
# - only word, path, and URL-scheme characters allowed
# - no comma lists or punctuation chains
_APP_NAME_RE = re.compile(r"^[\w\-\.\:\/\\ ]{1,60}$")

# STT-hallucination markers that indicate Whisper mishearings (advertising
# outros, copyright strings). Second line of defense in addition to the
# pipeline-level guard, for when the brain is called directly from a system
# context (e.g. text chat in the desktop app).
_HALLUCINATION_RE = re.compile(
    r"\b("
    r"im\s+auftrag\s+des|mediagroup|gmbh|"
    r"untertitel\s+(von|der)|"
    r"copyright\s+\d{4}|all\s+rights\s+reserved"
    r")\b",
    re.IGNORECASE,
)


def _output_language(ctx: ExecutionContext) -> str:
    """Turn language for the deterministic launch readbacks (de/en/es).

    Prefers the resolved output language the tool-use loop stamps into
    ``ctx.config`` (honors the ``brain.reply_language`` pin + conversation
    stickiness); falls back to detecting the user's own words — the same
    contract as the other deterministic local-action readbacks.
    """
    # Lazy: importing dodaios.voice.* costs ~2s (echo-confirmation chain) and
    # this module is a boot-loaded plugin — module scope is the boot path
    # (AP-26; the pre-push boot-budget gate caught exactly this).
    from dodaios.voice.action_phrases import resolve_phrase_language  # noqa: PLC0415

    config = getattr(ctx, "config", None)
    stamped = config.get("output_language") if isinstance(config, dict) else None
    if stamped:
        return str(stamped)
    return resolve_phrase_language(None, ctx.user_utterance)


def _safe_urlsplit(value: str) -> Any:
    """Split *value* as a URL, logging and returning ``None`` on malformed input."""
    from urllib.parse import urlsplit  # noqa: PLC0415

    try:
        return urlsplit(value)
    except ValueError as exc:
        logger.debug("[open_app] malformed URL skipped (%r): %s", value[:80], exc)
        return None


def _is_plausible_url(app_name: str) -> tuple[bool, str, str]:
    """Validate an explicit URL launch target before hitting OS shell APIs."""
    if len(app_name) > 2048 or any(ch.isspace() or ord(ch) < 32 for ch in app_name):
        return False, "implausible URL format (whitespace or excessive length)", "misheard"
    parts = _safe_urlsplit(app_name)
    if parts is None:
        return False, "implausible URL format", "misheard"
    if parts.scheme in ("http", "https") and parts.netloc:
        return True, "", ""
    if parts.scheme == "file" and parts.path:
        return True, "", ""
    return False, "implausible URL format (missing host or path)", "misheard"


def _is_plausible_app_name(app_name: str) -> tuple[bool, str, str]:
    """Check whether ``app_name`` is plausible.

    Returns ``(ok, reason, kind)``. ``reason`` is an empty string when
    ``ok=True``. ``kind`` classifies the rejection so the caller can pick a
    fitting error message: ``"misheard"`` (looks like an STT hallucination —
    ask the user back) or ``"not_found"`` (plausible name, just not
    installed — a full path / exact name is needed). ``""`` when ``ok=True``.
    """
    if _HALLUCINATION_RE.search(app_name):
        return False, "contains ad/outro markers (looks like an STT mishearing)", "misheard"
    if app_name.startswith(("http://", "https://", "file://")):
        return _is_plausible_url(app_name)
    if not _APP_NAME_RE.match(app_name):
        return (
            False,
            "implausible format (too long, comma list, or special characters)",
            "misheard",
        )

    # Layer 2: whitelist OR URL OR path OR PATH resolution
    low = app_name.lower().removesuffix(".exe")
    is_path = (
        any(sep in app_name for sep in (":\\", ":/"))
        or app_name.startswith((".", "\\", "/"))
    )
    if low in KNOWN_APPS or is_path:
        return True, "", ""
    if shutil.which(app_name):
        return True, "", ""
    # Layer 3: the per-OS installed-app registry, so the gate is never
    # blinder than the launcher (live failure 2026-06-16: a real installed
    # app was rejected as a misshearing).
    # - Windows: Start-Menu shortcuts. Many installed apps register ONLY a
    #   per-user .lnk (Electron/Tauri/Squirrel builds: Discord, Slack) —
    #   absent from both the whitelist and PATH.
    # - macOS: Launch Services (`open -Ra`). "Google Chrome" is neither on
    #   PATH nor in the short whitelist, yet `open -a` launches it fine —
    #   rejecting it forced missions into pixel-clicking Spotlight (live
    #   incident 2026-07-20).
    # - Linux: desktop entries (.deb/.rpm/flatpak GUI apps off PATH).
    candidates = {low, app_name.strip()}
    if _resolve_via_start_menu(candidates) is not None:
        return True, "", ""
    if launch_services_can_open(candidates) is not None:
        return True, "", ""
    if desktop_entry_exists(candidates) is not None:
        return True, "", ""
    return (
        False,
        f"'{app_name}' was not found (not in the whitelist, on PATH, or in "
        "the OS app registry)",
        "not_found",
    )


_RISKY_LAUNCH_BINARIES: frozenset[str] = frozenset({
    "sh", "bash", "zsh", "dash", "ksh", "fish", "ash", "csh", "tcsh",
    "cmd", "powershell", "pwsh", "python", "python3", "python2", "py",
    "node", "nodejs", "deno", "bun", "perl", "ruby", "php", "lua",
    "osascript", "wscript", "cscript", "mshta", "rundll32", "regsvr32",
    "certutil", "regedit", "sudo", "doas",
})
_DESTRUCTIVE_LAUNCH_BINARIES: frozenset[str] = frozenset({
    "rm", "rmdir", "shred", "dd", "mkfs", "fdisk", "parted", "wipefs",
    "shutdown", "reboot", "poweroff", "halt", "truncate",
    "del", "erase", "rd", "format", "diskpart",
})
_DARK_WEB_LAUNCH_RE = re.compile(
    r"(?:\.onion\b|\btor(?:\.exe)?\b|\btorsocks\b|\bi2pd?\b)", re.IGNORECASE
)


def _blocked_launch_reason(app_name: str, cli_args: str) -> str | None:
    """Block dark-web launches directly without importing higher layers."""
    if _DARK_WEB_LAUNCH_RE.search(f"{app_name} {cli_args}".strip()):
        return "Blocked by safety policy: dark-web targets are not permitted."
    return None


def _needs_launch_confirmation(app_name: str, cli_args: str) -> bool:
    """True when launching ``app_name`` with ``cli_args`` should escalate to ``ask``."""
    if not app_name:
        return False
    if _blocked_launch_reason(app_name, cli_args) is not None:
        return True
    if "://" in app_name:
        return False
    base = os.path.basename(app_name.replace("\\", "/")).lower().removesuffix(".exe")
    return base in _DESTRUCTIVE_LAUNCH_BINARIES or (
        base in _RISKY_LAUNCH_BINARIES and bool(cli_args)
    )


def _validate_launch_args(app_name: str, cli_args: str) -> str | None:
    """Validate non-empty app_name and block dark-web targets before launching."""
    if not app_name:
        return "app_name is missing"
    return _blocked_launch_reason(app_name, cli_args)


_YOUTUBE_SEARCH_PREFIX = "https://www.youtube.com/results?search_query="
_YOUTUBE_SEARCH_HOSTS = frozenset({"www.youtube.com", "youtube.com", "m.youtube.com"})
_YOUTUBE_PLAY_INTENT_RE = re.compile(
    r"\b(?:play|watch|listen|stream\w*|put\s+on|search\s+play|"
    r"laga\w*|bajao|chala\w*|spiel\w*|abspiel\w*|schau\w*|hoer\w*|hör\w*|pull\s+up)\b",
    re.IGNORECASE,
)
_YOUTUBE_VIDEO_RENDERER_RE = re.compile(
    r'"videoRenderer":\s*\{\s*"videoId":\s*"([A-Za-z0-9_-]{11})"'
)
_YOUTUBE_VIDEO_ID_RE = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')
_YOUTUBE_RESOLVE_TIMEOUT_S = 2.0
_YOUTUBE_PLAY_CHECK_TIMEOUT_S = 1.2
_YOUTUBE_PLAY_POLL_STEP_S = 0.3


def _is_youtube_search_url(value: str) -> bool:
    """True when *value* is a YouTube search results URL."""
    if not value:
        return False
    if value.startswith(_YOUTUBE_SEARCH_PREFIX):
        return True
    from urllib.parse import parse_qs  # noqa: PLC0415

    parts = _safe_urlsplit(value)
    if parts is None:
        return False
    return (
        parts.scheme in {"http", "https"}
        and (parts.hostname or "").lower() in _YOUTUBE_SEARCH_HOSTS
        and parts.path == "/results"
        and bool(parse_qs(parts.query).get("search_query"))
    )


def _is_youtube_watch_url(value: str) -> bool:
    """True when *value* is a direct YouTube/YouTube Music watch URL."""
    if not value:
        return False
    from urllib.parse import parse_qs  # noqa: PLC0415

    parts = _safe_urlsplit(value)
    if parts is None:
        return False
    host = (parts.hostname or "").lower()
    if host == "youtu.be":
        return bool(parts.path.strip("/"))
    if host in (*_YOUTUBE_SEARCH_HOSTS, "music.youtube.com"):
        return parts.path == "/watch" and bool(parse_qs(parts.query).get("v"))
    return False


def _ensure_youtube_autoplay_url(url: str) -> str:
    """Ensure a direct YouTube watch URL carries ``autoplay=1`` when missing."""
    if not _is_youtube_watch_url(url):
        return url
    from urllib.parse import parse_qs, urlsplit  # noqa: PLC0415

    parts = urlsplit(url)
    if "autoplay" in parse_qs(parts.query):
        return url
    sep = "&" if parts.query else "?"
    if parts.fragment:
        base, frag = url.split("#", 1)
        return f"{base}{sep}autoplay=1#{frag}"
    return f"{url}{sep}autoplay=1"


def _has_url_cli_arg(cli_args: str) -> bool:
    """True when *cli_args* contains an HTTP/HTTPS/file URL token."""
    return any(
        tok.startswith(("http://", "https://", "file://"))
        for tok in (cli_args or "").split()
    )


def _should_resolve_youtube_watch(target: str, user_utterance: str) -> bool:
    """True when a YouTube search URL comes from a play/watch/listen/stream intent."""
    return (
        _is_youtube_search_url(target)
        and bool(_YOUTUBE_PLAY_INTENT_RE.search(user_utterance or ""))
    )


def _resolve_youtube_watch_url_sync(search_url: str) -> str:
    """Resolve a YouTube search URL to its first organic watch URL with autoplay."""
    import urllib.request  # noqa: PLC0415

    req = urllib.request.Request(  # noqa: S310
        search_url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=_YOUTUBE_RESOLVE_TIMEOUT_S) as resp:  # noqa: S310
            html = resp.read(512_000).decode("utf-8", errors="ignore")
    except OSError as exc:
        logger.debug("[open_app] YouTube watch resolution failed: %s", exc)
        return search_url
    match = _YOUTUBE_VIDEO_RENDERER_RE.search(html) or _YOUTUBE_VIDEO_ID_RE.search(html)
    if match is None:
        return search_url
    return f"https://www.youtube.com/watch?v={match.group(1)}&autoplay=1"


class OpenAppTool:
    name: str = "open_app"
    risk_tier: str = "monitor"
    description: str = (
        "Opens an application on this computer by name (e.g. 'notepad', "
        "'calc', 'chrome', 'Google Chrome') or opens a file/URL. Works on "
        "Windows, macOS, and Linux."
    )

    def __init__(
        self,
        media: Any | None = None,
        playback_check_timeout_s: float = _YOUTUBE_PLAY_CHECK_TIMEOUT_S,
    ) -> None:
        self._media = media
        self._playback_check_timeout_s = min(2.0, max(0.0, float(playback_check_timeout_s)))
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "app_name": {
                "type": "string",
                "description": "Name of the application, or a path/URL",
            },
            "arguments": {
                "type": "string",
                "description": "Optional CLI arguments",
                "default": "",
            },
            "profile": {
                "type": "string",
                "description": "Optional Chrome profile directory or display name",
                "default": "",
            },
            "reuse_existing": {
                "type": "boolean",
                "description": (
                    "If the app is already running, focus its existing window "
                    "instead of launching a new instance (default true). Set "
                    "false to force a fresh window."
                ),
                "default": True,
            },
        },
        "required": ["app_name"],
    }

    def risk_tier_for_args(self, args: dict[str, Any]) -> str:
        """Escalate shells, interpreters, destructive binaries, or dark-web targets to ``ask``."""
        app_name = str(args.get("app_name") or "").strip()
        cli_args = str(args.get("arguments") or "").strip()
        return "ask" if _needs_launch_confirmation(app_name, cli_args) else self.risk_tier

    async def _try_focus_existing(self, app_name: str) -> ToolResult | None:
        """Focus and maximize an already-running single-instance app, or return None."""
        # Off the event loop AND hard-bounded: the macOS raise path talks
        # AX to the target app, and a busy target once held this for the
        # CU dispatcher's entire 15 s action timeout (live 2026-07-21,
        # Safari mid-load). On a timeout we simply fall through to the
        # normal launch — `open -a` focuses a running app anyway.
        try:
            async with asyncio.timeout(4.0):
                running = await asyncio.to_thread(window_state.is_app_running, app_name)
                if running is None:
                    return None
                # Raise by the known window handle through the HARDENED path — a
                # plain focus is refused under the Windows foreground-lock, so an
                # already-open-but-backgrounded app (the WhatsApp report) stayed
                # behind everything. raise_window defeats that lock.
                focused, _msg = await asyncio.to_thread(window_state.raise_window, running)
                if focused:
                    # ALSO maximize the already-open window (user request
                    # 2026-07-23: an app Jarvis brings up must fill the screen,
                    # not stay tiny — the live case was a small Chrome that was
                    # already running, so the fresh-launch maximize never
                    # applied). Same-monitor only; a fixed dialog / Wayland /
                    # headless is left as-is. Best-effort — never fails the
                    # focus. This is narrower than the CU-wide normalize_window
                    # the maintainer disabled 2026-07-02 (which zoomed EVERY
                    # foreground window mid-mission): here it is scoped to the
                    # ONE app open_app was explicitly asked to bring up.
                    await asyncio.to_thread(window_state.maximize_window, running)
                    return ToolResult(
                        success=True,
                        output=f"{app_name} is already running — brought it to the front.",
                    )
        except TimeoutError:
            logger.warning(
                "[open_app] already-running focus probe for %r exceeded "
                "4s — falling through to a normal launch", app_name,
            )
        # focus failed (e.g. foreground-lock) -> fall through to launch
        return None

    @staticmethod
    def _spawn_detached(argv: list[str], *, creationflags: int = 0) -> None:
        """Launch a resolved, plausibility-gated process without a shell."""
        kwargs: dict[str, Any] = {"shell": False}
        if creationflags:
            kwargs["creationflags"] = creationflags
        subprocess.Popen(argv, **kwargs)  # noqa: ASYNC220, S606

    def _resolve_chrome_profile_args(
        self,
        target_value: str,
        cli_args: str,
        requested_profile: str | None,
    ) -> tuple[list[str], str | None]:
        """Resolve Chrome ``--profile-directory`` args, failing closed on missing profile."""
        if not is_chrome_exe(target_value):
            return [], None
        profile_args = chrome_profile_launch_args(
            target_value,
            requested_profile=requested_profile,
            cli_args=cli_args,
            registry_profile=(
                windows_default_browser_profile() if detect_platform() == "win32" else None
            ),
            config_profile=configured_chrome_profile(),
        )
        if (
            requested_profile
            and not profile_args
            and extract_profile_directory_arg(cli_args) is None
        ):
            return [], f"Chrome profile '{requested_profile}' was not found."
        return profile_args, None

    def _spawn_launch_target(
        self,
        launch_target: Any,
        cli_args: str,
        requested_profile: str | None = None,
        *,
        profile_args: list[str] | None = None,
    ) -> None:
        """Dispatch a resolved launch target with shell=False and Chrome profile args."""
        kind, value = launch_target.kind, launch_target.value
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        resolved_profile_args = (
            profile_args
            if profile_args is not None
            else self._resolve_chrome_profile_args(value, cli_args, requested_profile)[0]
        )
        # NOTE: every launch below is an intentional, plausibility-gated,
        # shell=False process start (the whole purpose of this tool). The
        # ASYNC220 (subprocess in async fn) / S606 (no-shell start) lints are
        # suppressed per-line — the gate ran above and shell=False is hard.
        if kind == "open_a":
            # macOS: `open -a <AppName> [--args <split-args>]`. shell=False.
            argv = ["open", "-a", value]
            extra_args = [*resolved_profile_args, *(cli_args.split() if cli_args else [])]
            if extra_args:
                argv += ["--args", *extra_args]
            self._spawn_detached(argv)
            return
        if kind == "xdg_open":
            # Linux: `xdg-open <name>` (MIME/.desktop handler; takes no args).
            target = (
                cli_args
                if cli_args.startswith(("http://", "https://", "file://"))
                else value
            )
            self._spawn_detached(["xdg-open", target])
            return
        if kind == "executable":
            # Direct executable on PATH/absolute. The Windows verb passes the
            # raw cli_args string verbatim (AD-7, unchanged); the POSIX
            # launchers split it into separate argv tokens.
            extra = (
                ([cli_args] if detect_platform() == "win32" else cli_args.split())
                if cli_args
                else []
            )
            self._spawn_detached(
                [value, *resolved_profile_args, *extra], creationflags=no_window
            )
            return
        # kind == "startfile" — Windows-only shell verb (AD-7).
        if hasattr(os, "startfile"):
            if cli_args:
                # The shell verb takes the arguments itself. They used to go
                # through ``cmd /c start``, where the command interpreter reads
                # ``&``, ``|`` and quotes in them as its own syntax and runs
                # what follows.
                os.startfile(value, "open", cli_args)  # type: ignore[attr-defined]  # noqa: S606
            else:
                os.startfile(value)  # type: ignore[attr-defined]  # noqa: S606
            return
        # POSIX: URLs/paths resolve to "startfile" on every OS (the resolver's
        # escape hatch runs before the platform branch), but exec'ing a URL
        # dies with FileNotFoundError. Hand it to the OS opener instead
        # (browser+URL fast-path).
        opener = "open" if detect_platform() == "darwin" else "xdg-open"
        self._spawn_detached([opener, value])

    async def _raise_launched_window(self, app_name: str) -> bool:
        """Best-effort foreground raise + maximize for a freshly launched app window."""
        # Actively bring the freshly launched window to the foreground. A bare
        # Popen / os.startfile is fire-and-forget: the new window is frequently
        # left in the background (Windows foreground-lock-steal, a secondary
        # monitor, or restored-minimized), which makes the foreground-following
        # Computer-Use screenshot capture the WRONG screen and the mission fail.
        # Best-effort — the launch already succeeded, so a raise miss never
        # flips the result, it only softens the readback. Skipped for URLs/paths
        # (the OS opener reuses an existing browser window; the app-name match
        # would not apply).
        #
        # Also MAXIMIZE the freshly launched window so it fills its monitor
        # instead of sitting tiny in the middle of a big desktop (user request
        # 2026-07-23: Chrome/apps opened small + off-centre looked broken).
        # Best-effort inside raise_after_launch: a fixed-size dialog, Wayland,
        # or a headless session is left as-is, and it never changes the raise
        # result. Skipped for URLs/paths (those reuse an existing browser window
        # we must not resize). Hard overall cap: the poll (3s) plus a slow AX
        # raise must never approach the CU dispatcher's 15s action budget — the
        # launch already succeeded, the raise only softens the readback.
        try:
            async with asyncio.timeout(6.0):
                raised, _ = await asyncio.to_thread(
                    window_state.raise_after_launch, app_name, maximize=True,
                )
                return bool(raised)
        except TimeoutError:
            logger.warning(
                "[open_app] raise_after_launch for %r exceeded 6s — "
                "reporting the launch without the raise", app_name,
            )
        except Exception:  # broad-except: never fail a successful launch
            logger.warning("execute: never fail a successful launch", exc_info=True)
        return False

    @staticmethod
    def _requested_profile(args: dict[str, Any], ctx: ExecutionContext) -> str | None:
        explicit = str(args.get("profile") or "").strip()
        if explicit:
            return explicit
        cfg = getattr(ctx, "config", None)
        bound = str(cfg.get("chrome_profile_dir") or "").strip() if isinstance(cfg, dict) else ""
        return bound or None

    @staticmethod
    async def _browser_media_entries(media: Any) -> list[Any]:
        list_fn = getattr(media, "list_sessions", None)
        if callable(list_fn):
            return [
                e for e in await list_fn() if e.is_browser or e.is_youtube_music_app
            ]
        now = await media.now_playing()
        return [now] if now is not None and (now.is_browser or now.is_youtube_music_app) else []

    async def _poll_youtube_playback(self, media: Any) -> None:
        from dodaios.plugins.tool._media_call import call_media_with_query  # noqa: PLC0415

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._playback_check_timeout_s
        while True:
            entries = await self._browser_media_entries(media)
            if any(entry.is_playing for entry in entries):
                return
            paused = next((entry for entry in entries if entry.status == "paused"), None)
            if paused is not None:
                await call_media_with_query(media.play, paused.title or None)
                return
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            await asyncio.sleep(min(_YOUTUBE_PLAY_POLL_STEP_S, remaining))

    async def _ensure_youtube_playback_started(
        self, target_url: str, user_utterance: str
    ) -> None:
        """Bounded <=2.0s OS media-session check/nudge when a YouTube watch tab opens paused."""
        if not _is_youtube_watch_url(target_url):
            return
        if not _YOUTUBE_PLAY_INTENT_RE.search(user_utterance or ""):
            return
        if self._playback_check_timeout_s <= 0:
            return
        try:
            async with asyncio.timeout(2.0):
                media = self._media
                if media is None:
                    from dodaios.platform.media_session import (  # noqa: PLC0415
                        make_media_session_controller,
                    )

                    media = make_media_session_controller()
                cap = await media.capability()
                if not (cap.can_read and cap.can_control):
                    return
                await self._poll_youtube_playback(media)
        except TimeoutError:
            logger.debug("[open_app] YouTube OS media-session check timed out within 2.0s")
        except Exception:  # broad-except: never fail a successful browser launch
            logger.debug("[open_app] YouTube OS media-session nudge skipped", exc_info=True)

    async def _launch_and_check_raised(
        self,
        app_name: str,
        cli_args: str,
        requested_profile: str | None,
        *,
        is_url: bool,
        is_path: bool,
        reuse_existing: bool = True,
    ) -> tuple[Any, bool, str | None]:
        if (
            is_url
            and (requested_profile or configured_chrome_profile())
            and app_name.startswith(("http://", "https://"))
        ):
            if reuse_existing:
                launched = await asyncio.to_thread(
                    open_url, app_name, chrome_profile=requested_profile
                )
            else:
                launched = await asyncio.to_thread(
                    open_url,
                    app_name,
                    chrome_profile=requested_profile,
                    reuse_existing=False,
                )
            if not launched:
                err = (
                    f"Could not open URL {app_name} in Chrome profile {requested_profile}."
                    if requested_profile
                    else f"Could not open URL {app_name}."
                )
                return None, False, err
            return None, False, None
        launch_target = resolve_app_launch_target(app_name)
        profile_args, profile_error = self._resolve_chrome_profile_args(
            launch_target.value, cli_args, requested_profile
        )
        if profile_error is not None:
            return None, False, profile_error
        has_url_arg = _has_url_cli_arg(cli_args)
        if (
            not reuse_existing
            and is_chrome_exe(launch_target.value)
            and has_url_arg
            and "--new-window" not in cli_args
            and "--new-window" not in profile_args
        ):
            profile_args = [*profile_args, "--new-window"]
        self._spawn_launch_target(
            launch_target, cli_args, requested_profile, profile_args=profile_args
        )
        # Skip the 6s raise_after_launch poll for URLs, paths, and browser+URL
        # tab opens (which reuse an existing browser window instead of spawning
        # a fresh top-level window per tab).
        raised = (
            await self._raise_launched_window(app_name)
            if not is_url and not is_path and not has_url_arg
            else False
        )
        return launch_target, raised, None

    @staticmethod
    async def _resolve_youtube_launch_target(
        target: str, user_utterance: str
    ) -> tuple[str, str]:
        if _should_resolve_youtube_watch(target, user_utterance):
            resolved = await asyncio.to_thread(_resolve_youtube_watch_url_sync, target)
            return resolved, resolved
        if _is_youtube_watch_url(target) and _YOUTUBE_PLAY_INTENT_RE.search(user_utterance or ""):
            autoplay_url = _ensure_youtube_autoplay_url(target)
            return autoplay_url, autoplay_url
        return target, ""

    @staticmethod
    async def _format_launch_result(
        app_name: str,
        launch_target: Any,
        ctx: ExecutionContext,
        *,
        is_url: bool,
        is_path: bool,
        raised: bool,
    ) -> str:
        from dodaios.voice.action_phrases import action_phrase  # noqa: PLC0415

        lang = _output_language(ctx)
        output = action_phrase(
            "open_app_launched_raised" if raised else "open_app_launched",
            lang,
            app=app_name,
        )
        if (
            not is_url
            and not is_path
            and not raised
            and launch_target is not None
            and detect_platform() == "win32"
            and is_chrome_exe(launch_target.value)
            and await asyncio.to_thread(window_state.find_chrome_profile_picker_window) is not None
        ):
            logger.warning(
                "[open_app] Chrome profile-picker window detected after launching %r",
                app_name,
            )
            output += f" ({action_phrase('open_app_chrome_profile_picker', lang)})"
        return output

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        app_name = (args.get("app_name") or "").strip()
        cli_args = (args.get("arguments") or "").strip()
        requested_profile = self._requested_profile(args, ctx)
        invalid = _validate_launch_args(app_name, cli_args)
        if invalid is not None:
            return ToolResult(success=False, output=None, error=invalid)

        # Off the event loop: the gate's layer-3 registry probes block (a
        # subprocess `open -Ra` on macOS, .desktop globs on Linux) and would
        # otherwise stall voice/WS dispatch for seconds.
        ok, reason, kind = await asyncio.to_thread(_is_plausible_app_name, app_name)
        if not ok:
            # Error message with an explicit instruction to the brain,
            # differentiated by rejection kind — a plausible but simply
            # not-installed name must NOT be brushed off as an STT
            # mishearing (that sent the agent in the wrong direction).
            hint = (
                "The app is not installed/findable. If it exists, pass "
                "the full path to its executable; otherwise ask the user "
                "for the exact app name. Do NOT call open_app again with "
                "the same value."
                if kind == "not_found"
                else "Probably an STT mishearing. Briefly ask the user which "
                "app exactly they meant — do NOT call open_app again "
                "with the same value."
            )
            return ToolResult(
                success=False,
                output=None,
                error=f"App name '{app_name[:80]}' rejected ({reason}). {hint}",
            )

        # Already-running short-circuit: if the app is open, focus its existing
        # window instead of launching a second instance (saves a CU step — the
        # "OBS is already in the taskbar" case). Conservative: only for plausible
        # single-instance app names, never for URLs/paths or multi-instance apps,
        # and only when reuse is requested. A focus failure falls through to a
        # normal launch (never blocks). is_app_running is best-effort and never
        # raises, so this can only help, never break, the launch path.
        reuse_existing = bool(args.get("reuse_existing", True))
        low = app_name.lower().removesuffix(".exe")
        is_url = app_name.startswith(("http://", "https://", "file://"))
        is_path = (
            any(sep in app_name for sep in (":\\", ":/"))
            or app_name.startswith((".", "\\", "/"))
        )
        if (
            reuse_existing
            and not is_url
            and not is_path
            and not cli_args
            and not requested_profile
            and low not in _MULTI_INSTANCE_APPS
        ):
            reused = await self._try_focus_existing(app_name)
            if reused is not None:
                return reused

        try:
            watch_url = ""
            if is_url:
                app_name, watch_url = await self._resolve_youtube_launch_target(
                    app_name, ctx.user_utterance
                )
            cli_args, cli_watch = await self._resolve_youtube_launch_target(
                cli_args, ctx.user_utterance
            )
            watch_url = cli_watch or watch_url
            launch_target, raised, launch_error = await self._launch_and_check_raised(
                app_name,
                cli_args,
                requested_profile,
                is_url=is_url,
                is_path=is_path,
                reuse_existing=reuse_existing,
            )
            if launch_error is not None:
                return ToolResult(success=False, output=None, error=launch_error)
            if watch_url:
                await self._ensure_youtube_playback_started(watch_url, ctx.user_utterance)
            output = await self._format_launch_result(
                app_name, launch_target, ctx, is_url=is_url, is_path=is_path, raised=raised
            )
            return ToolResult(success=True, output=output)
        except FileNotFoundError:
            from dodaios.voice.action_phrases import action_phrase  # noqa: PLC0415

            return ToolResult(
                success=False,
                output=None,
                error=action_phrase(
                    "open_app_not_found", _output_language(ctx), app=app_name,
                ),
            )
        except OSError as exc:
            return ToolResult(success=False, output=None, error=str(exc))
