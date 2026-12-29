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
import unicodedata
from typing import Any
from urllib.parse import unquote

from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.platform import detect_platform, window_state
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
    if not _APP_NAME_RE.match(app_name):
        return (
            False,
            "implausible format (too long, comma list, or special characters)",
            "misheard",
        )

    # Layer 2: whitelist OR URL OR path OR PATH resolution
    low = app_name.lower().removesuffix(".exe")
    is_url = app_name.startswith(("http://", "https://", "file://"))
    is_path = (
        any(sep in app_name for sep in (":\\", ":/"))
        or app_name.startswith((".", "\\", "/"))
    )
    if low in KNOWN_APPS or is_url or is_path:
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
    "sh", "bash", "rbash", "zsh", "dash", "ksh", "fish", "ash", "csh", "tcsh",
    "cmd", "powershell", "pwsh", "python", "pythonw", "ipython", "py", "pyw",
    "node", "nodejs", "deno", "bun", "perl", "ruby", "irb", "php", "lua", "tclsh",
    "osascript", "wscript", "cscript", "mshta", "rundll32", "regsvr32",
    "certutil", "regedit", "sudo", "doas",
})
_DESTRUCTIVE_LAUNCH_BINARIES: frozenset[str] = frozenset({
    "rm", "rmdir", "shred", "dd", "mkfs", "fdisk", "parted", "wipefs",
    "shutdown", "reboot", "poweroff", "halt", "truncate",
    "del", "erase", "rd", "format", "diskpart",
})
#: Opening one is ordinary; what it is started with is a command.
_TERMINALS: frozenset[str] = frozenset({
    "xterm", "uxterm", "gnome-terminal", "konsole", "kitty", "alacritty", "terminator",
    "tilix", "wezterm", "ghostty", "xfce4-terminal", "x-terminal-emulator",
    "terminal", "iterm", "wt", "windowsterminal", "conhost",
})
#: Their argument is a folder to show.
_FILE_MANAGERS: frozenset[str] = frozenset({"explorer", "finder", "nautilus", "files"})
#: They take a web address, with or without ``https://`` in front.
_BROWSERS: frozenset[str] = frozenset({
    "chrome", "google-chrome", "chromium", "chromium-browser", "firefox", "edge", "msedge",
    "brave", "brave-browser", "opera", "vivaldi", "epiphany", "safari", "arc",
})
#: Options that only say how the window opens. Any other one may name a program, a
#: script, an extension or a profile, and each app has its own.
_WINDOW_OPTIONS: frozenset[str] = frozenset({
    "n", "new-window", "new-tab", "new-instance", "reuse-window", "app",
    "incognito", "inprivate", "private", "private-window",
    "start-maximized", "start-minimized", "start-fullscreen", "maximized", "minimized",
    "fullscreen", "writer", "calc", "impress",
})
_WEB_ADDRESS_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_SITE_RE = re.compile(r"(?:localhost|(?:[\w-]+\.)+[\w-]+)(?::\d+)?(?:[/?#]\S*)?")
_DARK_ADDRESS_RE = re.compile(
    r"\.onion\b|\.i2p(?=[:/?#\s]|$)|\btor2web\.|\bdark\.fail\b", re.IGNORECASE
)
_DARK_PROGRAM_RE = re.compile(
    r"\btor(?:\.exe)?\b|\btor-?browser|\btorsocks\b|\bi2p(?:d|router)?\b", re.IGNORECASE
)


def _as_opened(text: str) -> str:
    """``text`` as a browser reads an address: decoded, ordinary dots, nothing invisible."""
    plain = unicodedata.normalize("NFKC", unquote(unquote(text))).replace("\u3002", ".")
    return "".join(c for c in plain if unicodedata.category(c) != "Cf")


def _value(word: str) -> str:
    """What an argument hands over: ``--app=https://example.com`` counts as its address."""
    word = word.strip("\"'")
    return word.partition("=")[2].strip("\"'") if word.startswith("-") and "=" in word else word


def _blocked_launch_reason(app_name: str, cli_args: str) -> str | None:
    """Refuse a dark-web program or address, however it is written.

    Here and not in ``safety``, which a plugin does not import.
    """
    text = f"{app_name} {cli_args}"
    # "Tor" in the path of an ordinary address is a word, not the program.
    names = " ".join(word for word in text.split() if not _WEB_ADDRESS_RE.fullmatch(_value(word)))
    if _DARK_ADDRESS_RE.search(_as_opened(text)) or _DARK_PROGRAM_RE.search(_as_opened(names)):
        return "Blocked by safety policy: dark-web targets are not permitted."
    return None


def _program(app_name: str) -> str:
    """The program a name starts: ``python3.11`` and ``python.exe`` are both python."""
    base = os.path.basename(app_name.replace("\\", "/")).lower()
    base = re.sub(r"\.(?:exe|cmd|bat|com)$", "", base)
    base = base.partition(".")[0] if base.startswith("mkfs.") else base
    return re.sub(r"[\d.]+$", "", base) or base


def _only_opens(cli_args: str, program: str) -> bool:
    """Whether the arguments do no more than open a web address, choose the window or, in a
    file manager, show a folder. Everything else is a file or an instruction to the app."""
    if program in _FILE_MANAGERS:
        folder = os.path.expanduser(cli_args.strip("\"' "))
        if (
            not folder.replace("\\", "/").startswith("//")  # a server's share
            and os.path.isdir(folder)
            and not folder.rstrip("/").lower().endswith(".app")
        ):
            return True
    for word in cli_args.split():
        option, joined, _ = word.strip("\"'").partition("=")
        value = _value(word)
        web = _WEB_ADDRESS_RE.fullmatch(value) is not None
        if option.startswith("-"):
            if option.lstrip("-").lower() not in _WINDOW_OPTIONS or (joined and not web):
                return False
        elif not web and (
            program not in _BROWSERS or not _SITE_RE.fullmatch(value) or os.path.exists(value)
        ):
            return False  # ``page.html`` is a site only when no such file is here
    return True


def _needs_launch_confirmation(app_name: str, cli_args: str) -> bool:
    """True when launching ``app_name`` with ``cli_args`` should escalate to ``ask``."""
    if not app_name:
        return False
    if _blocked_launch_reason(app_name, cli_args) is not None:
        return True
    low = app_name.strip().lower()
    if "://" in low:
        return not low.startswith(("http://", "https://"))
    is_path = (
        any(sep in app_name for sep in (":\\", ":/", "/", "\\"))
        or app_name.startswith(".")
    )
    if is_path:
        return True
    program = _program(app_name)
    if program in _DESTRUCTIVE_LAUNCH_BINARIES or program in _RISKY_LAUNCH_BINARIES:
        return True
    if not cli_args.strip():
        return False
    known = low.removesuffix(".exe") in KNOWN_APPS or program in KNOWN_APPS
    return program in _TERMINALS or not known or not _only_opens(cli_args, program)


def _validate_launch_args(app_name: str, cli_args: str) -> str | None:
    """Validate non-empty app_name and block dark-web targets before launching."""
    if not app_name:
        return "app_name is missing"
    return _blocked_launch_reason(app_name, cli_args)


class OpenAppTool:
    name: str = "open_app"
    risk_tier: str = "monitor"
    description: str = (
        "Opens an application on this computer by name (e.g. 'notepad', "
        "'calc', 'chrome', 'Google Chrome') or opens a file/URL. Works on "
        "Windows, macOS, and Linux."
    )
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
        """Ask for a shell or interpreter, a destructive program, a command handed to a
        terminal, a file path and any address that is not http(s)."""
        app_name = str(args.get("app_name") or "").strip()
        cli_args = str(args.get("arguments") or "").strip()
        return "ask" if _needs_launch_confirmation(app_name, cli_args) else self.risk_tier

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        app_name = (args.get("app_name") or "").strip()
        cli_args = (args.get("arguments") or "").strip()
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
            if kind == "not_found":
                hint = (
                    "The app is not installed/findable. If it exists, pass "
                    "the full path to its executable; otherwise ask the user "
                    "for the exact app name. Do NOT call open_app again with "
                    "the same value."
                )
            else:
                hint = (
                    "Probably an STT mishearing. Briefly ask the user which "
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
        if reuse_existing and not is_url and not is_path and low not in _MULTI_INSTANCE_APPS:
            # Off the event loop AND hard-bounded: the macOS raise path talks
            # AX to the target app, and a busy target once held this for the
            # CU dispatcher's entire 15 s action timeout (live 2026-07-21,
            # Safari mid-load). On a timeout we simply fall through to the
            # normal launch — `open -a` focuses a running app anyway.
            try:
                async with asyncio.timeout(4.0):
                    running = await asyncio.to_thread(
                        window_state.is_app_running, app_name,
                    )
                    focused = False
                    if running is not None:
                        # Raise by the known window handle through the
                        # HARDENED path — a plain focus is refused under the
                        # Windows foreground-lock, so an already-open-but-
                        # backgrounded app (the WhatsApp report) stayed
                        # behind everything. raise_window defeats that lock.
                        focused, _msg = await asyncio.to_thread(
                            window_state.raise_window, running,
                        )
                        if focused:
                            # ALSO maximize the already-open window (user
                            # request 2026-07-23: an app Jarvis brings up must
                            # fill the screen, not stay tiny — the live case was
                            # a small Chrome that was already running, so the
                            # fresh-launch maximize never applied). Same-monitor
                            # only; a fixed dialog / Wayland / headless is left
                            # as-is. Best-effort — never fails the focus. This is
                            # narrower than the CU-wide normalize_window the
                            # maintainer disabled 2026-07-02 (which zoomed EVERY
                            # foreground window mid-mission): here it is scoped to
                            # the ONE app open_app was explicitly asked to bring
                            # up.
                            await asyncio.to_thread(
                                window_state.maximize_window, running,
                            )
            except TimeoutError:
                focused = False
                logger.warning(
                    "[open_app] already-running focus probe for %r exceeded "
                    "4s — falling through to a normal launch", app_name,
                )
            if focused:
                return ToolResult(
                    success=True,
                    output=f"{app_name} is already running — brought it to the front.",
                )
            # focus failed (e.g. foreground-lock) -> fall through to launch

        try:
            launch_target = resolve_app_launch_target(app_name)
            kind = launch_target.kind
            value = launch_target.value
            no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            # NOTE: every launch below is an intentional, plausibility-gated,
            # shell=False process start (the whole purpose of this tool). The
            # ASYNC220 (subprocess in async fn) / S606 (no-shell start) lints are
            # suppressed per-line — the gate ran above and shell=False is hard.
            if kind == "open_a":
                # macOS: `open -a <AppName> [--args <split-args>]`. shell=False.
                argv = ["open", "-a", value]
                if cli_args:
                    argv += ["--args", *cli_args.split()]
                subprocess.Popen(argv, shell=False)  # noqa: ASYNC220, S606
            elif kind == "xdg_open":
                # Linux: `xdg-open <name>` (MIME/.desktop handler; takes no args).
                subprocess.Popen(["xdg-open", value], shell=False)  # noqa: ASYNC220, S606
            elif kind == "executable":
                # Direct executable on PATH/absolute. The Windows verb passes the
                # raw cli_args string verbatim (AD-7, unchanged); the POSIX
                # launchers split it into separate argv tokens.
                if cli_args:
                    extra = (
                        [cli_args] if detect_platform() == "win32" else cli_args.split()
                    )
                    subprocess.Popen(  # noqa: ASYNC220, S606
                        [value, *extra], shell=False, creationflags=no_window
                    )
                else:
                    subprocess.Popen(  # noqa: ASYNC220, S606
                        [value], shell=False, creationflags=no_window
                    )
            else:  # kind == "startfile" — Windows-only shell verb (AD-7).
                if hasattr(os, "startfile"):
                    if cli_args:
                        # The shell verb takes the arguments itself. They used
                        # to go through ``cmd /c start``, where the command
                        # interpreter reads ``&``, ``|`` and quotes in them as
                        # its own syntax and runs what follows.
                        os.startfile(value, "open", cli_args)  # type: ignore[attr-defined]  # noqa: S606
                    else:
                        os.startfile(value)  # type: ignore[attr-defined]  # noqa: S606
                else:
                    # POSIX: URLs/paths resolve to "startfile" on every OS
                    # (the resolver's escape hatch runs before the platform
                    # branch), but exec'ing a URL dies with FileNotFoundError.
                    # Hand it to the OS opener instead (browser+URL fast-path).
                    opener = "open" if detect_platform() == "darwin" else "xdg-open"
                    subprocess.Popen([opener, value], shell=False)  # noqa: ASYNC220, S606
            # Actively bring the freshly launched window to the foreground. A
            # bare Popen / os.startfile is fire-and-forget: the new window is
            # frequently left in the background (Windows foreground-lock-steal,
            # a secondary monitor, or restored-minimized), which makes the
            # foreground-following Computer-Use screenshot capture the WRONG
            # screen and the mission fail. Best-effort — the launch already
            # succeeded, so a raise miss never flips the result, it only softens
            # the readback. Skipped for URLs/paths (the OS opener reuses an
            # existing browser window; the app-name match would not apply).
            raised = False
            if not is_url and not is_path:
                # Also MAXIMIZE the freshly launched window so it fills its
                # monitor instead of sitting tiny in the middle of a big desktop
                # (user request 2026-07-23: Chrome/apps opened small + off-centre
                # looked broken). Best-effort inside raise_after_launch: a
                # fixed-size dialog, Wayland, or a headless session is left as-is,
                # and it never changes the raise result. Skipped for URLs/paths
                # (those reuse an existing browser window we must not resize).
                # Hard overall cap: the poll (3s) plus a slow AX raise must
                # never approach the CU dispatcher's 15s action budget — the
                # launch already succeeded, the raise only softens the
                # readback.
                try:
                    async with asyncio.timeout(6.0):
                        raised, _ = await asyncio.to_thread(
                            window_state.raise_after_launch, app_name,
                            maximize=True,
                        )
                except TimeoutError:
                    raised = False
                    logger.warning(
                        "[open_app] raise_after_launch for %r exceeded 6s — "
                        "reporting the launch without the raise", app_name,
                    )
                except Exception:  # broad-except: never fail a successful launch
                    logger.warning("execute: never fail a successful launch", exc_info=True)
                    raised = False
            from dodaios.voice.action_phrases import action_phrase  # noqa: PLC0415

            lang = _output_language(ctx)
            output = action_phrase(
                "open_app_launched_raised" if raised else "open_app_launched",
                lang,
                app=app_name,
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
