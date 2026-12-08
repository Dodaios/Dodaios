"""The MSIX redirection helpers moved to :mod:`dodaios.desktop_shell.msix_redirection`.

This module only re-exports the same objects, so every existing import keeps
working. Packages below ``dodaios.ui`` import from the new place.
"""

from __future__ import annotations

from dodaios.desktop_shell.msix_redirection import (
    container_shadow_path,
    package_family_name,
    publish_out_of_container,
    redirects_writes,
    remove_outside_container,
    reveal_real_path,
    shadow_path_for,
)

__all__ = [
    "container_shadow_path",
    "package_family_name",
    "publish_out_of_container",
    "redirects_writes",
    "remove_outside_container",
    "reveal_real_path",
    "shadow_path_for",
]
