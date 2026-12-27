"""Find the Devin CLI, and ask it who is signed in and which models it offers.

The sign-in stays in the CLI's own store: Dodaios never reads that file, it
only asks ``devin auth status``. These read-only questions, ``--version`` and
``models list`` are the only calls made outside a person's message.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

#: Where Devin Desktop keeps the CLI inside its own bundle. Measured on Windows;
#: the macOS and Linux paths follow the same bundle layout and are unverified.
_BUNDLE_BIN = ("resources", "app", "extensions", "windsurf", "devin", "bin")
_MAC_APPLICATIONS: tuple[Path, ...] = (Path("/Applications"),)
_LINUX_DESKTOP = Path("/usr/share/devin")

#: A question must never start the CLI's shared background daemon.
_IN_PROCESS: Final[tuple[str, ...]] = ("--process-model", "in-process")
_TIMEOUT_S: Final[float] = 20.0
_STATUS_TTL_S: Final[float] = 5.0
_MODELS_TTL_S: Final[float] = 600.0
_VERSION_TTL_S: Final[float] = 3600.0

#: ``question -> (asked at, answer)``.
_ANSWERS: dict[str, tuple[float, Any]] = {}
_ANSWERS_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class DevinAccount:
    """What ``devin auth status`` says. No secret is part of it."""

    signed_in: bool
    name: str = ""
    email: str = ""
    tier: str = ""


def _augment_path() -> None:
    """Refresh GUI-launched PATH entries when the platform helper can do so."""
    try:
        from dodaios.core.path_augment import ensure_cli_paths

        ensure_cli_paths()
    except Exception as exc:  # broad-except: detection still works on the inherited PATH
        log.debug("Devin CLI PATH augmentation failed: %s", type(exc).__name__)


def _official_locations() -> tuple[Path, ...]:
    """Entrypoints created by the vendor installers, in their documented locations."""
    home = Path.home()
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            return ()
        return (
            Path(local_app_data) / "devin" / "cli" / "bin" / "devin.exe",
            Path(local_app_data).joinpath("Programs", "Devin", *_BUNDLE_BIN, "devin.exe"),
        )

    xdg_data_home = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
    return (
        home / ".local" / "bin" / "devin",
        xdg_data_home / "devin" / "cli" / "_versions" / "current" / "bin" / "devin",
        *_desktop_bundles(home),
    )


def _desktop_bundles(home: Path) -> tuple[Path, ...]:
    """The CLI inside an installed Devin Desktop on macOS or Linux."""
    if sys.platform == "darwin":
        return tuple(
            root.joinpath("Devin.app", "Contents", "Resources", *_BUNDLE_BIN[1:], "devin")
            for root in (*_MAC_APPLICATIONS, home / "Applications")
        )
    return (_LINUX_DESKTOP.joinpath(*_BUNDLE_BIN, "devin"),)


def native_devin_data_dir() -> Path:
    """Return the vendor-managed root that retains CLI credentials and sessions."""
    if sys.platform == "win32":
        # Measured: ``auth status`` names %APPDATA%\devin\credentials.toml.
        app_data = os.environ.get("APPDATA")
        if app_data:
            return Path(app_data) / "devin"
    home = Path.home()
    return Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")) / "devin"


def resolve_devin_binary() -> str | None:
    """Return a known CLI entrypoint from PATH or an official install location."""
    _augment_path()
    names = ("devin.exe", "devin.cmd", "devin") if sys.platform == "win32" else ("devin",)
    for name in names:
        if found := shutil.which(name):
            return found
    for candidate in _official_locations():
        if candidate.is_file():
            return str(candidate)
    return None


def has_no_screen() -> bool:
    """Whether a browser opened here would reach nobody who can use it."""
    if os.environ.get("SSH_CONNECTION"):
        return True
    if sys.platform.startswith("linux"):
        return not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return False


def _run(*arguments: str) -> str | None:
    """What one read-only CLI question prints; None when it could not be asked."""
    binary = resolve_devin_binary()
    if binary is None:
        return None
    try:
        result = subprocess.run(
            [binary, *arguments, *_IN_PROCESS],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT_S,
            check=False,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.info("module=devin question %s failed: %s", arguments[0], type(exc).__name__)
        return None
    return result.stdout if result.stdout.strip() else result.stderr


def forget_cached_answers() -> None:
    """Ask again next time: the sign-in just changed."""
    with _ANSWERS_LOCK:
        _ANSWERS.clear()


def _remembered(question: str, ttl: float, ask: Callable[[], Any]) -> Any:
    """``ask()``, reused while fresh; an unknown answer is never remembered."""
    with _ANSWERS_LOCK:
        kept = _ANSWERS.get(question)
    if kept is not None and time.monotonic() - kept[0] < ttl:
        return kept[1]
    answer = ask()
    if answer is not None:
        with _ANSWERS_LOCK:
            _ANSWERS[question] = (time.monotonic(), answer)
    return answer


def auth_status() -> DevinAccount | None:
    """Who is signed in; None when the CLI could not say."""
    return _remembered("auth", _STATUS_TTL_S, lambda: _parse_status(_run("auth", "status")))


def _parse_status(printed: str | None) -> DevinAccount | None:
    lines = [line.strip() for line in (printed or "").splitlines() if line.strip()]
    if not lines:
        return None
    if not lines[0].startswith("Logged in"):
        # Only the CLI saying so counts; a network error leaves it unknown.
        return DevinAccount(False) if "not logged in" in str(printed).lower() else None
    fields: dict[str, str] = {}
    for line in lines:
        key, found, value = line.partition(":")
        if found:
            fields.setdefault(key.strip(), value.strip())
    return DevinAccount(
        signed_in=True,
        name=fields.get("Name", ""),
        email=fields.get("Email", ""),
        tier=fields.get("Tier", ""),
    )


def cli_version() -> str:
    """The release the binary reports, e.g. ``"3000.15.14"``; "" when it cannot say."""
    return _remembered("version", _VERSION_TTL_S, lambda: _parse_version(_run("--version"))) or ""


def _parse_version(printed: str | None) -> str | None:
    """``devin 3000.15.14 (cfa79668e1a5)`` → ``"3000.15.14"``."""
    parts = (printed or "").split()
    if len(parts) >= 2 and parts[0] == "devin":
        return parts[1]
    return None


def _families() -> list[dict[str, Any]] | None:
    return _remembered(
        "models",
        _MODELS_TTL_S,
        lambda: _parse_families(_run("models", "list", "--format", "json")),
    )


def _parse_families(printed: str | None) -> list[dict[str, Any]] | None:
    try:
        families = json.loads(printed or "")["families"]
        return [family for family in families if family.get("slug")] or None
    except (ValueError, KeyError, TypeError, AttributeError):  # not the list: offer nothing
        return None


#: Effort suffixes Devin appends to variant UIDs, in ascending order.
_EFFORT_ORDER: Final[tuple[str, ...]] = ("none", "low", "medium", "high", "xhigh", "max")
#: Speed-tier suffixes Devin appends after the effort suffix: ``(tier_id, label)``.
_SPEED_SUFFIXES: Final[tuple[tuple[str, str], ...]] = (
    ("lightning", "Ultrafast"),
    ("fast", "Fast"),
    ("priority", "Fast"),
)
_SPEED_NOTE: Final[str] = "Faster output, uses more of your plan"

_COST_INPUT_RE: Final[re.Pattern[str]] = re.compile(
    r"\$\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*1m\s+input\b", re.IGNORECASE
)
_COST_OUTPUT_RE: Final[re.Pattern[str]] = re.compile(
    r"\$\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*1m\s+output\b", re.IGNORECASE
)


def _parse_cost_summary(summary: str | None) -> tuple[float, float] | None:
    """Extract ``(input_per_mtok, output_per_mtok)`` from a Devin ``cost_summary`` string.

    Example: ``"$2 / 1M Input · $0.2 / 1M Cached input · $10 / 1M Output"`` -> ``(2.0, 10.0)``.
    """
    text = (summary or "").strip()
    if not text:
        return None
    in_match = _COST_INPUT_RE.search(text)
    out_match = _COST_OUTPUT_RE.search(text)
    if in_match is None or out_match is None:
        return None
    try:
        in_usd = float(in_match.group(1))
        out_usd = float(out_match.group(1))
    except ValueError:
        return None
    if in_usd < 0 or out_usd < 0:
        return None
    return (in_usd, out_usd)


def _parse_variant_uid(uid: str) -> tuple[str, str]:
    """Extract ``(effort, speed)`` from a Devin ``model_uid``.

    Examples: ``"swe-2-1-high-lightning"`` -> ``("high", "lightning")``,
    ``"gpt-6-sol-none-priority"`` -> ``("none", "priority")``,
    ``"adaptive"`` -> ``("", "")``. Fusion combos (``-sidekick-``) are skipped.
    """
    low = (uid or "").strip().lower()
    if not low or "-sidekick-" in low:
        return "", ""
    speed = ""
    for suffix, _label in _SPEED_SUFFIXES:
        token = f"-{suffix}"
        if low.endswith(token):
            speed = suffix
            low = low[: -len(token)]
            break
    effort = ""
    for level in _EFFORT_ORDER:
        if low.endswith(f"-{level}"):
            effort = level
            break
    return effort, speed


def read_devin_models() -> list[dict[str, Any]]:
    """The model families the account offers, with per-model effort, speed and rates."""
    rows: list[dict[str, Any]] = []
    for family in _families() or []:
        efforts_seen: set[str] = set()
        speeds_seen: list[dict[str, str]] = []
        speed_ids: set[str] = set()
        standard_rates: tuple[float, float] | None = None
        fallback_rates: tuple[float, float] | None = None
        for variant in family.get("variants") or []:
            if not isinstance(variant, dict):
                continue
            effort, speed = _parse_variant_uid(str(variant.get("model_uid") or ""))
            if effort:
                efforts_seen.add(effort)
            if speed and speed not in speed_ids:
                speed_ids.add(speed)
                label = dict(_SPEED_SUFFIXES).get(speed, speed.title())
                # The picker only offers a tier that says what it costs.
                speeds_seen.append(
                    {"id": speed, "label": label, "note": _SPEED_NOTE, "cost": "allowance"}
                )
            rates = _parse_cost_summary(variant.get("cost_summary"))
            if rates is not None:
                if fallback_rates is None:
                    fallback_rates = rates
                if not speed and standard_rates is None:
                    standard_rates = rates
        row: dict[str, Any] = {
            "id": str(family["slug"]),
            "label": str(family.get("family_label") or family["slug"]),
            "efforts": [lvl for lvl in _EFFORT_ORDER if lvl in efforts_seen],
        }
        if speeds_seen:
            row["speeds"] = speeds_seen
        picked_rates = standard_rates or fallback_rates
        if picked_rates is not None:
            row["input_per_mtok"] = picked_rates[0]
            row["output_per_mtok"] = picked_rates[1]
        rows.append(row)
    return rows


def model_family_names(slug: str) -> set[str]:
    """Every id and label a session might use for the family ``slug``."""
    names = {slug}
    for family in _families() or []:
        if family.get("slug") != slug:
            continue
        names.update(str(family.get(key) or "") for key in ("family_uid", "family_label"))
        for variant in family.get("variants") or []:
            names.update(str(variant.get(key) or "") for key in ("model_uid", "label"))
    names.discard("")
    return names


def _nearest_lower_effort(wanted: str, available: list[str]) -> str:
    if wanted in available:
        return wanted
    if wanted not in _EFFORT_ORDER:
        return available[0]
    idx = _EFFORT_ORDER.index(wanted)
    lower = [lvl for lvl in _EFFORT_ORDER[: idx + 1] if lvl in available]
    return lower[-1] if lower else available[0]


def resolve_model_variant(
    slug: str,
    offered: tuple[str, ...],
    *,
    effort: str = "",
    speed: str = "",
    current: str = "",
) -> str:
    """Pick the offered ACP model value for ``(slug, effort, speed)``, or ``""``."""
    names = model_family_names(slug)
    family_offered = [value for value in offered if value in names]
    if not family_offered:
        return ""
    wanted_effort = (effort or "").strip().lower()
    wanted_speed = (speed or "").strip().lower()
    if not wanted_effort and not wanted_speed:
        for candidate in (current, slug, *family_offered):
            if candidate in names and candidate in offered:
                return candidate
        return family_offered[0]

    parsed = [(value, *_parse_variant_uid(value)) for value in family_offered]
    current_effort = _parse_variant_uid(current)[0] if current in names else ""

    def pick_in_speed(target_speed: str) -> str:
        tier = [(v, e) for v, e, s in parsed if s == target_speed]
        if not tier:
            return ""
        by_effort = {e: v for v, e in tier}
        if wanted_effort:
            efforts_here = [e for _, e in tier if e]
            if efforts_here:
                return by_effort[_nearest_lower_effort(wanted_effort, efforts_here)]
            return tier[0][0]
        # Only speed was picked: prefer the base (effortless) variant, else current's effort.
        if "" in by_effort:
            return by_effort[""]
        if current_effort and current_effort in by_effort:
            return by_effort[current_effort]
        return tier[0][0]

    if wanted_speed:
        if chosen := pick_in_speed(wanted_speed):
            return chosen
    if chosen := pick_in_speed(""):
        return chosen
    return current if current in family_offered else family_offered[0]
