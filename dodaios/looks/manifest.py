"""The ``look.json`` manifest of a look pack (format ``dodaios-look/1``).

A look is a folder with ``look.json``, an HTML entry page, a preview picture
and the files the page loads (``docs/looks.md``). The page only ever runs
inside a sandboxed frame; this module owns the rules a manifest must satisfy.

Every rejection raises :class:`LookManifestError` with a short, user-readable
English sentence, because the message reaches the settings page verbatim.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard

LOOK_FORMAT = "dodaios-look/1"

#: A look id: a lowercase slug. Ids are matched before they touch the disk.
LOOK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")

#: Ids no pack may take: ``orb`` is the built-in voice orb.
RESERVED_IDS = frozenset({"orb", "none", "default"})

#: A file path inside the pack: forward slashes, no dot segments, no drive.
_SEGMENT = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}"
_REL_PATH_RE = re.compile(rf"^(?:{_SEGMENT}/){{0,4}}{_SEGMENT}$")

#: Names Windows opens as a device, whatever the extension.
_WINDOWS_DEVICES = frozenset(
    ["con", "prn", "aux", "nul", *(f"{port}{n}" for port in ("com", "lpt") for n in range(1, 10))]
)

_VERSION_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")
_SPDX_RE = re.compile(r"^[A-Za-z0-9.+-]{2,40}(?: (?:AND|OR) [A-Za-z0-9.+-]{2,40}){0,3}$")

#: File kinds a pack may hold, by lowercase suffix, with the media type the
#: server sends. Anything else makes the pack invalid.
ALLOWED_TYPES: Mapping[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".bin": "application/octet-stream",
    ".ktx2": "image/ktx2",
    ".hdr": "application/octet-stream",
    ".woff2": "font/woff2",
    ".wasm": "application/wasm",
}

PREVIEW_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg"})

#: Limits of one pack on disk.
MAX_PACK_BYTES = 64 * 1024 * 1024
MAX_PACK_FILES = 300
MAX_MANIFEST_BYTES = 32 * 1024

MAX_NAME_CHARS = 40
MAX_DESCRIPTION_CHARS = 200
MAX_AUTHOR_CHARS = 60
MAX_ATTRIBUTION_CHARS = 200
MAX_HOMEPAGE_CHARS = 200

#: Limits for optional declarative look settings (``look.json`` -> ``settings``).
MAX_LOOK_SETTINGS = 32
MAX_SETTING_OPTIONS = 24
MAX_SETTING_LOCALES = 16
MAX_SETTING_LABEL_CHARS = 60
MAX_SETTING_GROUP_CHARS = 40
MAX_SETTING_VALUE_CHARS = 48

_SETTING_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_LOCALE_KEY_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")
_SETTING_TYPES = frozenset({"range", "color", "boolean", "select"})
_COMMON_SETTING_KEYS = frozenset({"key", "type", "label", "labels", "group", "groups", "default"})
_TYPE_EXTRA_KEYS: Mapping[str, frozenset[str]] = {
    "range": frozenset({"min", "max", "step"}),
    "color": frozenset(),
    "boolean": frozenset(),
    "select": frozenset({"options"}),
}
_OPTION_KEYS = frozenset({"value", "label", "labels"})


class LookManifestError(ValueError):
    """A look pack breaks a rule of the ``dodaios-look/1`` format."""


@dataclass(frozen=True)
class LookSettingOption:
    """One choice of a ``select`` setting in ``look.json``."""

    value: str
    label: str
    labels: tuple[tuple[str, str], ...] = ()

    def to_public(self) -> dict[str, Any]:
        out: dict[str, Any] = {"value": self.value, "label": self.label}
        if self.labels:
            out["labels"] = dict(self.labels)
        return out


@dataclass(frozen=True)
class LookSetting:
    """One declarative control the host renders for a look."""

    key: str
    type: str
    label: str
    default: int | float | bool | str
    labels: tuple[tuple[str, str], ...] = ()
    group: str = ""
    groups: tuple[tuple[str, str], ...] = ()
    min: float | None = None
    max: float | None = None
    step: float | None = None
    options: tuple[LookSettingOption, ...] = ()

    def to_public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "type": self.type,
            "label": self.label,
            "default": self.default,
        }
        if self.labels:
            out["labels"] = dict(self.labels)
        if self.group:
            out["group"] = self.group
        if self.groups:
            out["groups"] = dict(self.groups)
        if self.type == "range":
            out["min"] = self.min
            out["max"] = self.max
            if self.step is not None:
                out["step"] = self.step
        elif self.type == "select":
            out["options"] = [opt.to_public() for opt in self.options]
        return out


@dataclass(frozen=True)
class LookManifest:
    """A validated ``look.json``."""

    id: str
    name: str
    description: str
    author: str
    version: str
    license: str
    entry: str
    preview: str
    attribution: str = ""
    homepage: str = ""
    builtin: bool = False
    settings: tuple[LookSetting, ...] = ()

    def to_public(self) -> dict[str, Any]:
        """The fields the settings page and the marketplace show."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "author": self.author,
            "version": self.version,
            "license": self.license,
            "attribution": self.attribution,
            "homepage": self.homepage,
            "builtin": self.builtin,
            "settings": [setting.to_public() for setting in self.settings],
        }


def is_safe_rel_path(value: object) -> TypeGuard[str]:
    """True for a relative pack path such as ``assets/core.glb``."""
    if not isinstance(value, str) or not _REL_PATH_RE.match(value):
        return False
    return not any(
        part.endswith(".") or part.split(".")[0].lower() in _WINDOWS_DEVICES
        for part in value.split("/")
    )


def suffix_of(rel_path: str) -> str:
    dot = rel_path.rfind(".")
    return rel_path[dot:].lower() if dot > rel_path.rfind("/") else ""


def _plain_text(value: object, where: str, limit: int, *, required: bool) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise LookManifestError(f"'{where}' must be text.")
    value = value.strip()
    if required and not value:
        raise LookManifestError(f"look.json needs a '{where}'.")
    if len(value) > limit:
        raise LookManifestError(f"'{where}' is longer than {limit} characters.")
    if any(ord(ch) < 32 for ch in value):
        raise LookManifestError(f"'{where}' contains control characters.")
    return value


def _text(data: Mapping[str, Any], key: str, limit: int, *, required: bool) -> str:
    return _plain_text(data.get(key, ""), key, limit, required=required)


def _locale_map(value: object, where: str, limit: int) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        raise LookManifestError(f"'{where}' must be a map of language codes to text.")
    if len(value) > MAX_SETTING_LOCALES:
        raise LookManifestError(f"'{where}' may hold at most {MAX_SETTING_LOCALES} languages.")
    entries: list[tuple[str, str]] = []
    for raw_lang, raw_text in value.items():
        if not isinstance(raw_lang, str) or not _LOCALE_KEY_RE.match(raw_lang):
            raise LookManifestError(f"'{where}' has an invalid language key '{raw_lang}'.")
        text = _plain_text(raw_text, f"{where}.{raw_lang}", limit, required=True)
        entries.append((raw_lang.lower(), text))
    return tuple(entries)


def _finite_number(value: object, where: str) -> float:
    import math

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LookManifestError(f"'{where}' must be a number.")
    num = float(value)
    if not math.isfinite(num):
        raise LookManifestError(f"'{where}' must be a finite number.")
    return num


def _parse_range_setting(
    item: Mapping[str, Any],
    where: str,
    common: dict[str, Any],
) -> LookSetting:
    lo = _finite_number(item.get("min"), f"{where}.min")
    hi = _finite_number(item.get("max"), f"{where}.max")
    if hi <= lo:
        raise LookManifestError(f"'{where}.max' must be greater than '{where}.min'.")
    step_raw = item.get("step")
    step: float | None = None
    if step_raw is not None:
        step = _finite_number(step_raw, f"{where}.step")
        if step <= 0:
            raise LookManifestError(f"'{where}.step' must be greater than zero.")
    default_num = _finite_number(item.get("default"), f"{where}.default")
    if default_num < lo or default_num > hi:
        raise LookManifestError(f"'{where}.default' must lie between min and max.")
    return LookSetting(**common, default=default_num, min=lo, max=hi, step=step)


def _parse_color_setting(
    item: Mapping[str, Any],
    where: str,
    common: dict[str, Any],
) -> LookSetting:
    default_color = item.get("default")
    if not isinstance(default_color, str) or not _COLOR_RE.match(default_color):
        raise LookManifestError(f"'{where}.default' must be a #rrggbb hex color.")
    return LookSetting(**common, default=default_color.lower())


def _parse_boolean_setting(
    item: Mapping[str, Any],
    where: str,
    common: dict[str, Any],
) -> LookSetting:
    default_bool = item.get("default")
    if not isinstance(default_bool, bool):
        raise LookManifestError(f"'{where}.default' must be true or false.")
    return LookSetting(**common, default=default_bool)


def _parse_select_setting(
    item: Mapping[str, Any],
    where: str,
    common: dict[str, Any],
) -> LookSetting:
    raw_options = item.get("options")
    if not isinstance(raw_options, list) or len(raw_options) < 2:
        raise LookManifestError(f"'{where}.options' must have at least 2 choices.")
    if len(raw_options) > MAX_SETTING_OPTIONS:
        raise LookManifestError(
            f"'{where}.options' may hold at most {MAX_SETTING_OPTIONS} choices."
        )
    options: list[LookSettingOption] = []
    values: set[str] = set()
    for opt_index, raw_opt in enumerate(raw_options):
        opt_where = f"{where}.options[{opt_index}]"
        if not isinstance(raw_opt, Mapping):
            raise LookManifestError(f"'{opt_where}' must be an object.")
        extra_opt = sorted(set(raw_opt) - _OPTION_KEYS)
        if extra_opt:
            raise LookManifestError(f"'{opt_where}' has an unsupported field '{extra_opt[0]}'.")
        val = _plain_text(
            raw_opt.get("value"), f"{opt_where}.value", MAX_SETTING_VALUE_CHARS, required=True
        )
        if val in values:
            raise LookManifestError(f"Duplicate option value '{val}' in '{where}'.")
        values.add(val)
        opt_label = _plain_text(
            raw_opt.get("label"), f"{opt_where}.label", MAX_SETTING_LABEL_CHARS, required=True
        )
        opt_labels = _locale_map(
            raw_opt.get("labels"), f"{opt_where}.labels", MAX_SETTING_LABEL_CHARS
        )
        options.append(LookSettingOption(value=val, label=opt_label, labels=opt_labels))
    default_sel = item.get("default")
    if not isinstance(default_sel, str) or default_sel not in values:
        raise LookManifestError(f"'{where}.default' must match one of its option values.")
    return LookSetting(**common, default=default_sel, options=tuple(options))


_SETTING_PARSERS = {
    "range": _parse_range_setting,
    "color": _parse_color_setting,
    "boolean": _parse_boolean_setting,
    "select": _parse_select_setting,
}


def _parse_one_setting(item: object, index: int, seen: set[str]) -> LookSetting:
    where = f"settings[{index}]"
    if not isinstance(item, Mapping):
        raise LookManifestError(f"'{where}' must be an object.")
    key = item.get("key")
    if not isinstance(key, str) or not _SETTING_KEY_RE.match(key):
        raise LookManifestError(
            f"'{where}.key' must be 1 to 48 lowercase letters, digits, underscores or dashes."
        )
    if key in seen:
        raise LookManifestError(f"Duplicate setting key '{key}'.")
    seen.add(key)

    kind = item.get("type")
    if not isinstance(kind, str) or kind not in _SETTING_TYPES:
        raise LookManifestError(f"'{where}.type' must be one of range, color, boolean or select.")
    extra = sorted(set(item) - (_COMMON_SETTING_KEYS | _TYPE_EXTRA_KEYS[kind]))
    if extra:
        raise LookManifestError(f"'{where}' has an unsupported field '{extra[0]}'.")

    common: dict[str, Any] = {
        "key": key,
        "type": kind,
        "label": _plain_text(
            item.get("label"), f"{where}.label", MAX_SETTING_LABEL_CHARS, required=True
        ),
        "labels": _locale_map(item.get("labels"), f"{where}.labels", MAX_SETTING_LABEL_CHARS),
        "group": _plain_text(
            item.get("group"), f"{where}.group", MAX_SETTING_GROUP_CHARS, required=False
        ),
        "groups": _locale_map(item.get("groups"), f"{where}.groups", MAX_SETTING_GROUP_CHARS),
    }
    return _SETTING_PARSERS[kind](item, where, common)


def _parse_settings(raw: object) -> tuple[LookSetting, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise LookManifestError("'settings' must be a list.")
    if len(raw) > MAX_LOOK_SETTINGS:
        raise LookManifestError(f"A look may declare at most {MAX_LOOK_SETTINGS} settings.")
    seen: set[str] = set()
    return tuple(_parse_one_setting(item, index, seen) for index, item in enumerate(raw))


def parse_manifest(data: object, *, builtin: bool = False) -> LookManifest:
    """Validate a decoded ``look.json``; raise :class:`LookManifestError`."""
    if not isinstance(data, Mapping):
        raise LookManifestError("look.json must hold one JSON object.")
    if data.get("format") != LOOK_FORMAT:
        raise LookManifestError(f'look.json must say "format": "{LOOK_FORMAT}".')

    look_id = data.get("id")
    if not isinstance(look_id, str) or not LOOK_ID_RE.match(look_id):
        raise LookManifestError(
            "'id' must be 2 to 48 lowercase letters, digits or dashes, "
            "starting with a letter or digit."
        )
    if look_id in RESERVED_IDS:
        raise LookManifestError(f"The id '{look_id}' is reserved.")

    version = _text(data, "version", 14, required=True)
    if not _VERSION_RE.match(version):
        raise LookManifestError("'version' must look like 1.0.0.")

    license_id = _text(data, "license", 120, required=True)
    if not _SPDX_RE.match(license_id):
        raise LookManifestError("'license' must be an SPDX license id such as Apache-2.0.")

    entry = data.get("entry", "index.html")
    if not is_safe_rel_path(entry) or suffix_of(entry) != ".html":
        raise LookManifestError("'entry' must be a relative path to an .html file in the pack.")

    preview = data.get("preview")
    if not is_safe_rel_path(preview) or suffix_of(preview) not in PREVIEW_SUFFIXES:
        raise LookManifestError(
            "'preview' must be a relative path to a .png, .jpg, .webp or .svg file."
        )

    homepage = _text(data, "homepage", MAX_HOMEPAGE_CHARS, required=False)
    if homepage and not homepage.startswith("https://"):
        raise LookManifestError("'homepage' must start with https://.")

    settings = _parse_settings(data.get("settings"))

    return LookManifest(
        id=look_id,
        name=_text(data, "name", MAX_NAME_CHARS, required=True),
        description=_text(data, "description", MAX_DESCRIPTION_CHARS, required=False),
        author=_text(data, "author", MAX_AUTHOR_CHARS, required=True),
        version=version,
        license=license_id,
        entry=entry,
        preview=preview,
        attribution=_text(data, "attribution", MAX_ATTRIBUTION_CHARS, required=False),
        homepage=homepage,
        builtin=builtin,
        settings=settings,
    )
