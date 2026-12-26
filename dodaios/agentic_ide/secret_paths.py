"""Credential file names excluded when sharing workspace material with another process."""

from __future__ import annotations

import fnmatch
from pathlib import PurePosixPath

#: File names that hold credentials. Matched on the base name, case-insensitive.
SECRET_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.tfvars",
    "*credentials*.json",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    ".pypirc",
    ".npmrc",
    "login data",
    "cookies",
)
#: Templates that document a secret's shape without holding one.
SECRET_TEMPLATES = (".env.example", ".env.sample", ".env.template", ".env.dist")


def is_secret_name(path: str) -> bool:
    """True for a file whose name says it holds credentials."""
    name = PurePosixPath(path.replace("\\", "/")).name.casefold()
    if name in SECRET_TEMPLATES:
        return False
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in SECRET_PATTERNS)
