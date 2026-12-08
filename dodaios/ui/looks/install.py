"""The look installer moved to :mod:`dodaios.looks.install`.

This module only re-exports the same objects, so every existing import keeps
working. Packages below ``dodaios.ui`` import from the new place.
"""

from __future__ import annotations

from dodaios.looks.install import (
    ALLOWED_HOSTS,
    MAX_ARCHIVE_BYTES,
    LookInstallError,
    allowed_url,
    download,
    install_archive,
    installed_ids,
    uninstall,
)

__all__ = [
    "ALLOWED_HOSTS",
    "LookInstallError",
    "MAX_ARCHIVE_BYTES",
    "allowed_url",
    "download",
    "install_archive",
    "installed_ids",
    "uninstall",
]
