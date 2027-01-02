"""Runtime writes for the ``[ui]`` appearance picks: pet, look, expressiveness, app icon.

Split out of ``config_writer`` along the appearance seam so that module stops
growing (the file-size ratchet). ``config_writer`` re-exports these names, so
existing ``config_writer.set_*`` callers keep working; the ``_patch_table``
import stays inside each function to keep this module free of an import cycle.
"""

from __future__ import annotations

from pathlib import Path

from .config import DEFAULT_CONFIG_FILE


def set_pet_id(pet_id: str, *, path: Path = DEFAULT_CONFIG_FILE) -> None:
    """Persist ``[ui] pet_id`` (the active pet, docs/pets.md).

    TOML-only (not drift-guarded). Whether the
    pet exists is the caller's check; a value that is not even id-shaped is
    refused here, so a bad request can never put a path or garbage into the
    shared file.
    """
    from dodaios.core.config import normalize_pet_id  # noqa: PLC0415
    from dodaios.core.config_writer import _patch_table  # noqa: PLC0415

    normalized = normalize_pet_id(pet_id)
    if normalized is None:
        raise ValueError(f"not a pet id: {pet_id!r}")
    _patch_table(path, "ui", "pet_id", normalized)


def set_pet_expressiveness(level: str, *, path: Path = DEFAULT_CONFIG_FILE) -> None:
    """Persist ``[ui] pet_expressiveness`` (``calm`` | ``normal`` | ``lively``).

    The live switch happens in every open window through the
    ``PetExpressivenessChanged`` bus event; this write only fixes the boot
    default (docs/features/assistant-presence/spec.md FR-16).
    """
    from dodaios.core.config_writer import _patch_table  # noqa: PLC0415

    _patch_table(path, "ui", "pet_expressiveness", level)


def set_pet_app_icon(enabled: bool, *, path: Path = DEFAULT_CONFIG_FILE) -> None:
    """Persist ``[ui] pet_app_icon`` (the active pet's face as the app icon).

    The open windows switch through ``dodaios.ui.app_icon``; this
    write fixes the choice for the next start.
    """
    from dodaios.core.config_writer import _patch_table  # noqa: PLC0415

    _patch_table(path, "ui", "pet_app_icon", bool(enabled))


def set_look_id(look_id: str, *, path: Path = DEFAULT_CONFIG_FILE) -> None:
    """Persist ``[ui] look_id`` (the in-app look, docs/looks.md).

    Whether the look exists is the caller's check; a value that is not
    id-shaped is refused, so no path or garbage reaches the shared file.
    """
    from dodaios.core.config import normalize_look_id  # noqa: PLC0415
    from dodaios.core.config_writer import _patch_table  # noqa: PLC0415

    normalized = normalize_look_id(look_id)
    if normalized is None:
        raise ValueError(f"not a look id: {look_id!r}")
    _patch_table(path, "ui", "look_id", normalized)
