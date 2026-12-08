"""The look manifest checks moved to :mod:`dodaios.looks.manifest`.

This module only re-exports the same objects, so every existing import keeps
working. Packages below ``dodaios.ui`` import from the new place.
"""

from __future__ import annotations

from dodaios.looks.manifest import (
    ALLOWED_TYPES,
    LOOK_FORMAT,
    LOOK_ID_RE,
    MAX_ATTRIBUTION_CHARS,
    MAX_AUTHOR_CHARS,
    MAX_DESCRIPTION_CHARS,
    MAX_HOMEPAGE_CHARS,
    MAX_LOOK_SETTINGS,
    MAX_MANIFEST_BYTES,
    MAX_NAME_CHARS,
    MAX_PACK_BYTES,
    MAX_PACK_FILES,
    MAX_SETTING_GROUP_CHARS,
    MAX_SETTING_LABEL_CHARS,
    MAX_SETTING_LOCALES,
    MAX_SETTING_OPTIONS,
    MAX_SETTING_VALUE_CHARS,
    PREVIEW_SUFFIXES,
    RESERVED_IDS,
    LookManifest,
    LookManifestError,
    LookSetting,
    LookSettingOption,
    is_safe_rel_path,
    parse_manifest,
    suffix_of,
)

__all__ = [
    "ALLOWED_TYPES",
    "LOOK_FORMAT",
    "LOOK_ID_RE",
    "LookManifest",
    "LookManifestError",
    "LookSetting",
    "LookSettingOption",
    "MAX_ATTRIBUTION_CHARS",
    "MAX_AUTHOR_CHARS",
    "MAX_DESCRIPTION_CHARS",
    "MAX_HOMEPAGE_CHARS",
    "MAX_LOOK_SETTINGS",
    "MAX_MANIFEST_BYTES",
    "MAX_NAME_CHARS",
    "MAX_PACK_BYTES",
    "MAX_PACK_FILES",
    "MAX_SETTING_GROUP_CHARS",
    "MAX_SETTING_LABEL_CHARS",
    "MAX_SETTING_LOCALES",
    "MAX_SETTING_OPTIONS",
    "MAX_SETTING_VALUE_CHARS",
    "PREVIEW_SUFFIXES",
    "RESERVED_IDS",
    "is_safe_rel_path",
    "parse_manifest",
    "suffix_of",
]
