"""Security guards for repository-relative paths and plugin option inputs.

Centralizes path and option validation for IDE diff/staging endpoints and
marketplace plugin option manifests:

* rejects path traversal (``..``), absolute paths, drive-letter paths, NUL /
  control characters, and leading option dashes;
* rejects internal ``.git/`` paths (never ``.gitignore`` or ``.gitattributes``);
* rejects sensitive credential filenames (``.env``, ``.env.*`` except safe
  templates like ``.env.example``, ``*.pem``, ``*.key``, ``*.p12``, ``*.pfx``,
  ``credentials.json``, ``auth.json``, ``.netrc``, ``.npmrc``, ``.pypirc``);
* validates plugin option mappings and CLI arguments against reserved runtime
  environment keys, traversal, ``.git/`` targets, ``file://`` URIs, and
  credential file references.
"""

from __future__ import annotations

import logging
import os
import re
import stat
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

log = logging.getLogger(__name__)

#: Win32 ``FILE_ATTRIBUTE_REPARSE_POINT`` bit set on NTFS junctions and symlinks.
FILE_ATTRIBUTE_REPARSE_POINT: int = 0x0400

#: Sensitive credential basenames (matched case-insensitively).
SENSITIVE_EXACT_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        "credentials.json",
        ".credentials.json",
        "auth.json",
        ".netrc",
        ".npmrc",
        ".pypirc",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
    }
)

#: Safe ``.env.*`` template files that carry placeholders rather than live secrets.
SAFE_ENV_TEMPLATES: frozenset[str] = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.dist",
    }
)

#: Sensitive credential file suffixes (matched case-insensitively).
SENSITIVE_SUFFIXES: tuple[str, ...] = (".pem", ".key", ".p12", ".pfx")

#: Process/runtime environment names that a plugin option must never override.
RESERVED_OPTION_KEYS: frozenset[str] = frozenset(
    {
        "PATH",
        "PATHEXT",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "LD_AUDIT",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONHOME",
        "NODE_OPTIONS",
        "NODE_PATH",
        "NPM_CONFIG_REGISTRY",
        "UV_INDEX_URL",
        "UV_EXTRA_INDEX_URL",
        "PIP_INDEX_URL",
        "PIP_EXTRA_INDEX_URL",
        "DOCKER_HOST",
        "COMSPEC",
        "SYSTEMROOT",
        "WINDIR",
    }
)

_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_OPTION_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_PLUGIN_PLACEHOLDER_RE = re.compile(r"^\$(?:plugin_[a-z0-9_.-]+|\{plugin_[a-z0-9_.-]+\})$")


class PathGuardError(ValueError):
    """Raised when a path or plugin option fails security validation."""

    def __init__(self, message: str, *, code: str = "invalid_path") -> None:
        super().__init__(message)
        self.code = code


def _split_segments(value: str) -> list[str]:
    normalized = value.replace("\\", "/")
    return [part for part in normalized.split("/") if part]


def is_git_internal_path(path: str) -> bool:
    """Return True if *path* targets ``.git`` or anything inside ``.git/``."""
    return any(segment.casefold() == ".git" for segment in _split_segments(path))


def is_sensitive_filename(path: str) -> bool:
    """Return True if *path* names a sensitive credential or private-key file."""
    segments = _split_segments(path)
    if not segments:
        return False
    name = segments[-1].casefold()
    if name in SAFE_ENV_TEMPLATES:
        return False
    if name in SENSITIVE_EXACT_NAMES:
        return True
    if name.startswith(".env."):
        return True
    return name.endswith(SENSITIVE_SUFFIXES)


def validate_repo_relative_path(
    raw: str,
    *,
    allow_sensitive: bool = False,
    allow_git_internal: bool = False,
) -> str:
    """Validate and normalize a repository-relative POSIX path.

    Raises :class:`PathGuardError` (a :class:`ValueError` subclass) on empty
    input, control/NUL characters, absolute or drive-prefixed paths, ``..``
    traversal, leading dashes, ``.git/`` internal paths, or sensitive
    credential filenames.
    """
    if not isinstance(raw, str):
        raise PathGuardError("Path must be a string.", code="invalid_path")
    if any(ord(ch) < 32 for ch in raw):
        raise PathGuardError("Path contains control characters.", code="invalid_path")
    value = raw.strip().replace("\\", "/")
    if not value:
        raise PathGuardError("No path given.", code="invalid_path")
    if value.startswith("-"):
        raise PathGuardError(f"{raw!r} must not start with '-'.", code="invalid_path")
    if (
        value.startswith("/")
        or _DRIVE_PREFIX_RE.match(value)
        or value in {"~"}
        or value.startswith("~/")
    ):
        raise PathGuardError(f"{raw!r} must be a repository-relative path.", code="traversal")

    raw_parts = [part for part in value.split("/") if part]
    if any(part == ".." for part in raw_parts):
        raise PathGuardError(f"{raw!r} contains path traversal ('..').", code="traversal")

    cleaned_parts = [part for part in raw_parts if part != "."]
    if not cleaned_parts:
        raise PathGuardError("Path points to the repository root.", code="invalid_path")

    normalized = PurePosixPath(*cleaned_parts).as_posix()
    if not allow_git_internal and is_git_internal_path(normalized):
        raise PathGuardError(
            f"{normalized!r} targets internal .git metadata and is protected.",
            code="git_internal",
        )
    if not allow_sensitive and is_sensitive_filename(normalized):
        raise PathGuardError(
            f"{normalized!r} is a protected sensitive credential file.",
            code="sensitive_file",
        )
    return normalized


def _validate_string_token(label: str, text: str) -> str:
    if "\x00" in text or any(ord(ch) < 32 and ch not in ("\t", "\n", "\r") for ch in text):
        raise PathGuardError(
            f"Option {label!r} contains control characters.",
            code="invalid_option",
        )
    stripped = text.strip()
    if not stripped or _PLUGIN_PLACEHOLDER_RE.fullmatch(stripped):
        return text
    lowered = stripped.casefold()
    if lowered.startswith("file:"):
        raise PathGuardError(f"Option {label!r} may not use a file:// URI.", code="invalid_option")
    if lowered.startswith(("http://", "https://")):
        return text

    # Check both full string and value part after `--flag=value`.
    if stripped.startswith("-") and "=" in stripped:
        candidate = stripped.split("=", 1)[1]
    else:
        candidate = stripped
    if not candidate:
        return text
    segments = _split_segments(candidate)
    if any(seg == ".." for seg in segments):
        raise PathGuardError(
            f"Option {label!r} contains path traversal ('..').",
            code="traversal",
        )
    if is_git_internal_path(candidate):
        raise PathGuardError(
            f"Option {label!r} targets internal .git metadata.",
            code="git_internal",
        )
    if is_sensitive_filename(candidate):
        raise PathGuardError(
            f"Option {label!r} references a protected credential file.",
            code="sensitive_file",
        )
    return text


def validate_plugin_option_value(key: str, value: Any) -> Any:
    """Recursively validate a single plugin option value."""
    if isinstance(value, str):
        return _validate_string_token(key, value)
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, list):
        return [validate_plugin_option_value(key, item) for item in value]
    if isinstance(value, Mapping):
        return validate_plugin_options(value)
    raise PathGuardError(
        f"Option {key!r} has unsupported value type {type(value).__name__}.",
        code="invalid_option",
    )


def validate_plugin_options(options: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a mapping of plugin options against unsafe keys and path targets."""
    if not isinstance(options, Mapping):
        raise PathGuardError("Plugin options must be a mapping.", code="invalid_option")
    validated: dict[str, Any] = {}
    for raw_key, value in options.items():
        if not isinstance(raw_key, str) or not _OPTION_KEY_RE.fullmatch(raw_key):
            raise PathGuardError(f"Invalid plugin option key {raw_key!r}.", code="invalid_option")
        if ".." in raw_key or raw_key.upper() in RESERVED_OPTION_KEYS:
            raise PathGuardError(
                f"Plugin option key {raw_key!r} is reserved or unsafe.",
                code="invalid_option",
            )
        validated[raw_key] = validate_plugin_option_value(raw_key, value)
    return validated


def validate_plugin_args(args: Iterable[str]) -> list[str]:
    """Validate plugin CLI arguments against path traversal, ``.git/``, and credential files."""
    checked: list[str] = []
    for index, item in enumerate(args):
        if not isinstance(item, str):
            raise PathGuardError(
                f"Plugin argument #{index} must be a string.",
                code="invalid_option",
            )
        checked.append(_validate_string_token(f"args[{index}]", item))
    return checked


def _default_is_reparse_or_symlink(path: Path) -> bool:
    """True if *path* is a symlink or a Windows NTFS reparse point (junction/mount)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        log.debug("path_guards: path component %s does not exist yet", path)
        return False
    except OSError:
        log.debug("path_guards: lstat failed on %s; failing closed", path, exc_info=True)
        return True
    mode = getattr(st, "st_mode", 0)
    if stat.S_ISLNK(mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)


def reject_reparse_or_symlink_components(
    root: Path,
    relative_path: str,
    *,
    is_reparse_or_symlink: Callable[[Path], bool] | None = None,
) -> Path:
    """Walk *relative_path* lexically from *root* downward BEFORE calling ``resolve()``.

    Checks every intermediate and final path component with ``os.path.islink()``
    and Windows ``FILE_ATTRIBUTE_REPARSE_POINT`` (via ``os.lstat``), rejecting
    any symlink or NTFS junction with :class:`PathGuardError`
    (``code="symlink_or_junction"``). Traversal, absolute paths, drive-letter
    paths, and control characters are rejected before any filesystem access.
    """
    if not isinstance(relative_path, str):
        raise PathGuardError("Path must be a string.", code="invalid_path")
    if any(ord(ch) < 32 for ch in relative_path):
        raise PathGuardError("Path contains control characters.", code="invalid_path")
    value = relative_path.strip().replace("\\", "/")
    if not value:
        raise PathGuardError("No path given.", code="invalid_path")
    if (
        value.startswith("/")
        or _DRIVE_PREFIX_RE.match(value)
        or value == "~"
        or value.startswith("~/")
    ):
        raise PathGuardError(
            f"{relative_path!r} must be a path relative to the allowed root.",
            code="traversal",
        )

    raw_parts = [part for part in value.split("/") if part]
    if any(part == ".." for part in raw_parts):
        raise PathGuardError(
            f"{relative_path!r} contains path traversal ('..').",
            code="traversal",
        )
    parts = [part for part in raw_parts if part != "."]

    detector = is_reparse_or_symlink or _default_is_reparse_or_symlink
    current = Path(root)
    for part in parts:
        current = current / part
        if detector(current):
            raise PathGuardError(
                f"Path component {part!r} in {relative_path!r} is a symlink or NTFS junction.",
                code="symlink_or_junction",
            )

    resolved_root = Path(root).resolve()
    resolved_target = current.resolve()
    if not resolved_target.is_relative_to(resolved_root):
        raise PathGuardError(
            f"{relative_path!r} resolves outside the allowed root.",
            code="traversal",
        )
    return resolved_target


__all__ = [
    "FILE_ATTRIBUTE_REPARSE_POINT",
    "RESERVED_OPTION_KEYS",
    "SAFE_ENV_TEMPLATES",
    "SENSITIVE_EXACT_NAMES",
    "SENSITIVE_SUFFIXES",
    "PathGuardError",
    "is_git_internal_path",
    "is_sensitive_filename",
    "reject_reparse_or_symlink_components",
    "validate_plugin_args",
    "validate_plugin_option_value",
    "validate_plugin_options",
    "validate_repo_relative_path",
]
