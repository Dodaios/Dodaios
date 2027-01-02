"""Find, validate and decode pet packs (``docs/pets.md``).

Built-in pets ship under ``dodaios/ui/pets/builtin/<id>/``; user-created pets
live under ``<DATA_DIR>/pets/<u…id>/``. :func:`load_pet` turns a folder into a
:class:`PetPack` whose frames are ready to draw: RGBA at source size, binary
alpha, and no pixel in the exact magenta colour key.

Pure Pillow, no OS-specific code: the REST routes and the pet scripts
(``scripts/pets/``) use the same loader.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from PIL import Image, ImageChops

from dodaios.core.pet_defaults import DEFAULT_PET_ID
from dodaios.ui.pets.manifest import (
    BUILTIN_ID_RE,
    MAX_SHEET_BYTES,
    USER_ID_RE,
    PetManifest,
    PetManifestError,
    check_act_cells,
    check_cells,
    check_sheet_size,
    parse_manifest,
)
from dodaios.ui.pets.motion import (
    MAX_CLIP_BYTES,
    MotionManifest,
    is_motion_data,
    parse_motion_manifest,
)
from dodaios.ui.pets.states import NO_PET_ID, PET_STATES

_log = logging.getLogger(__name__)

#: A pet of either format: a sprite sheet or a poster with video clips.
AnyPetManifest = PetManifest | MotionManifest

MANIFEST_NAME = "pet.json"

#: The colour key a keyed renderer makes transparent (pure magenta). Sprites
#: never use it.
COLOR_KEY: tuple[int, int, int] = (255, 0, 255)

#: Alpha at or above this counts as opaque; everything else is gone.
ALPHA_THRESHOLD = 128

#: A pet.json larger than this is not a manifest.
_MAX_MANIFEST_BYTES = 64 * 1024


@dataclass(frozen=True)
class PetPack:
    """A loaded pet: its manifest plus decoded frames for every state.

    ``frames`` has an entry for EVERY state in ``PET_STATES``; a state the
    manifest does not declare shares its fallback's tuple.
    """

    manifest: PetManifest
    directory: Path
    frames: Mapping[str, tuple[Image.Image, ...]]
    #: Decoded idle acts by name (empty when the pet has none).
    acts: Mapping[str, tuple[Image.Image, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )


def builtin_root() -> Path:
    """Folder holding the built-in pets (``dodaios/ui/pets/builtin``)."""
    return Path(__file__).resolve().parent / "builtin"


def custom_root(data_dir: Path | None = None) -> Path:
    """Folder holding user-created pets: ``<DATA_DIR>/pets``. Not created here."""
    if data_dir is None:
        from dodaios.core import config  # lazy: scripts may run without it loaded

        data_dir = config.DATA_DIR
    return Path(data_dir) / "pets"


def find_pet_dir(pet_id: str, *, data_dir: Path | None = None) -> tuple[Path, bool] | None:
    """Return ``(folder, builtin)`` for ``pet_id``, or ``None``.

    Built-in pets win over user pets. ``"none"``, an unknown id and anything
    that is not a well-formed id return ``None``; ids are matched against
    strict patterns before they touch the filesystem, so no id can escape
    the pet folders.
    """
    if not isinstance(pet_id, str) or pet_id == NO_PET_ID:
        return None
    if BUILTIN_ID_RE.match(pet_id) and not USER_ID_RE.match(pet_id):
        folder = _child_folder(builtin_root(), pet_id)
        if folder is not None and (folder / MANIFEST_NAME).is_file():
            return folder, True
    if USER_ID_RE.match(pet_id):
        folder = _child_folder(custom_root(data_dir), pet_id)
        if folder is not None and (folder / MANIFEST_NAME).is_file():
            return folder, False
    return None


def _child_folder(root: Path, name: str) -> Path | None:
    """``root / name`` when it stays a direct child of ``root``, else ``None``.

    The id patterns already rule out separators and dots; this second check
    keeps the guarantee local to the one place a request value becomes a path.
    """
    base = os.path.normpath(os.path.abspath(root))
    full = os.path.normpath(os.path.join(base, name))
    if not full.startswith(base + os.sep) or os.path.dirname(full) != base:
        return None
    return Path(full)


def read_manifest(pet_dir: Path, *, builtin: bool) -> AnyPetManifest:
    """Parse ``pet.json`` in ``pet_dir`` and check it against its files.

    A sprite pet is checked against its sheet's size (from the PNG header
    only, so listing many pets stays cheap); a motion pet
    (``dodaios.ui.pets.motion``) against the presence and size of its poster
    and clips. Raises :class:`PetManifestError` for any broken rule or
    unreadable file.
    """
    pet_dir = Path(pet_dir)
    manifest_path = pet_dir / MANIFEST_NAME
    try:
        if manifest_path.stat().st_size > _MAX_MANIFEST_BYTES:
            raise PetManifestError("pet.json is too large.")
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise PetManifestError("The pet folder has no pet.json.") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PetManifestError("pet.json could not be read as JSON.") from exc
    if is_motion_data(data):
        motion = parse_motion_manifest(data, builtin=builtin)
        if motion.id != pet_dir.name:
            raise PetManifestError(
                f"pet.json names the id '{motion.id}' but its folder is '{pet_dir.name}'."
            )
        _check_motion_files(pet_dir, motion)
        return motion
    manifest = parse_manifest(data, builtin=builtin)
    if manifest.id != pet_dir.name:
        raise PetManifestError(
            f"pet.json names the id '{manifest.id}' but its folder is '{pet_dir.name}'."
        )
    check_cells(manifest, *_probe_png(pet_dir / manifest.sheet, manifest.sheet))
    if manifest.acts and manifest.acts_sheet is not None:
        check_act_cells(manifest, *_probe_png(pet_dir / manifest.acts_sheet, manifest.acts_sheet))
    return manifest


def _check_motion_files(pet_dir: Path, manifest: MotionManifest) -> None:
    """Every file a motion pet names exists, is a regular file and is within its cap."""
    for name in manifest.files():
        path = pet_dir / name
        cap = MAX_SHEET_BYTES if name == manifest.poster else MAX_CLIP_BYTES
        try:
            if path.is_symlink() or not path.is_file():
                raise PetManifestError(f"The file '{name}' is missing.")
            if path.stat().st_size > cap:
                raise PetManifestError(f"The file '{name}' is too large.")
        except OSError as exc:
            raise PetManifestError(f"The file '{name}' could not be read.") from exc


def media_path(pet_dir: Path, manifest: AnyPetManifest, name: str) -> Path | None:
    """The path of a file the pet serves by ``name``, or ``None``.

    Only names the manifest itself lists are served (a sprite pet's sheets,
    a motion pet's poster and clips), so a request can never reach another
    file in the folder.
    """
    if isinstance(manifest, MotionManifest):
        allowed: tuple[str, ...] = manifest.files()
    else:
        allowed = (manifest.sheet,) + ((manifest.acts_sheet,) if manifest.acts_sheet else ())
    if name not in allowed:
        return None
    return Path(pet_dir) / name


def _probe_png(path: Path, name: str) -> tuple[int, int]:
    """The ``(width, height)`` of a sheet, from its header only."""
    try:
        if path.stat().st_size > MAX_SHEET_BYTES:
            raise PetManifestError("The sprite sheet is larger than 2 MB.")
        with Image.open(path) as probe:
            if probe.format != "PNG":
                raise PetManifestError("The sprite sheet must be a PNG image.")
            return probe.size
    except FileNotFoundError as exc:
        raise PetManifestError(f"The sprite sheet '{name}' is missing.") from exc
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise PetManifestError("The sprite sheet could not be read as a PNG.") from exc


def normalize_sheet(image: Image.Image) -> Image.Image:
    """Return ``image`` as RGBA with binary alpha and no exact colour-key pixel.

    Alpha at or above :data:`ALPHA_THRESHOLD` becomes 255, everything else
    becomes fully transparent black. An opaque pixel that is exactly
    ``#FF00FF`` is nudged to ``#FE00FE`` so a renderer's colour key never
    punches a hole into the sprite.
    """
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A").point(lambda v: 255 if v >= ALPHA_THRESHOLD else 0)
    clean = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    clean.paste(rgba.convert("RGB"), mask=alpha)
    clean.putalpha(alpha)
    key_mask = _exact_color_mask(clean, COLOR_KEY, alpha)
    if key_mask.getbbox() is not None:
        clean.paste(_nudged(COLOR_KEY) + (255,), mask=key_mask)
    return clean


def load_pet(pet_dir: Path, *, builtin: bool) -> PetPack:
    """Load and decode the pet in ``pet_dir``. Raises :class:`PetManifestError`."""
    pet_dir = Path(pet_dir)
    manifest = read_manifest(pet_dir, builtin=builtin)
    if isinstance(manifest, MotionManifest):
        raise PetManifestError("A motion pet has no sprite sheet to decode.")
    sheet = _decode(pet_dir / manifest.sheet)
    size = manifest.frame_size
    by_row: dict[str, tuple[Image.Image, ...]] = {}
    frames: dict[str, tuple[Image.Image, ...]] = {}
    for state in PET_STATES:
        resolved, spec = manifest.spec_for(state)
        if resolved not in by_row:
            top = spec.row * size
            by_row[resolved] = tuple(
                sheet.crop((col * size, top, (col + 1) * size, top + size))
                for col in range(spec.frames)
            )
        frames[state] = by_row[resolved]
    acts: dict[str, tuple[Image.Image, ...]] = {}
    if manifest.acts and manifest.acts_sheet is not None:
        acts_sheet = _decode(pet_dir / manifest.acts_sheet)
        for name, spec in manifest.acts.items():
            top = spec.row * size
            acts[name] = tuple(
                acts_sheet.crop((col * size, top, (col + 1) * size, top + size))
                for col in range(spec.frames)
            )
    return PetPack(
        manifest=manifest,
        directory=pet_dir,
        frames=MappingProxyType(frames),
        acts=MappingProxyType(acts),
    )


def _decode(path: Path) -> Image.Image:
    try:
        with Image.open(path) as raw:
            raw.load()
            sheet = normalize_sheet(raw)
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise PetManifestError("The sprite sheet could not be decoded.") from exc
    check_sheet_size(*sheet.size)
    return sheet


_PET_CACHE_LOCK = threading.Lock()
_BUILTIN_CACHE: tuple[Path, int, tuple[AnyPetManifest, ...]] | None = None
_CUSTOM_CACHE: dict[Path, tuple[tuple[Any, ...], tuple[AnyPetManifest, ...]]] = {}


def _stat_mtime_size(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:  # missing pet file/folder contributes zero signature
        return (0, 0)


def _builtin_manifests() -> list[AnyPetManifest]:
    global _BUILTIN_CACHE
    root = builtin_root()
    try:
        root_mtime = root.stat().st_mtime_ns
    except OSError as exc:
        _log.error("built-in pets folder %s is unreadable: %s", root, exc)
        return []
    with _PET_CACHE_LOCK:
        if (
            _BUILTIN_CACHE is not None
            and _BUILTIN_CACHE[0] == root
            and _BUILTIN_CACHE[1] == root_mtime
        ):
            return list(_BUILTIN_CACHE[2])
    try:
        folders = [p for p in root.iterdir() if p.is_dir() and BUILTIN_ID_RE.match(p.name)]
    except OSError as exc:
        _log.error("built-in pets folder %s is unreadable: %s", root, exc)
        return []
    # Stable order: the default pet first, the rest alphabetically.
    folders.sort(key=lambda p: (p.name != DEFAULT_PET_ID, p.name))
    manifests: list[AnyPetManifest] = []
    for folder in folders:
        try:
            manifests.append(read_manifest(folder, builtin=True))
        except PetManifestError as exc:
            _log.warning("built-in pet %r skipped: %s", folder.name, exc)
    with _PET_CACHE_LOCK:
        _BUILTIN_CACHE = (root, root_mtime, tuple(manifests))
    return manifests


def list_custom(root: Path) -> list[AnyPetManifest]:
    """Every valid user pet under ``root``; broken ones are skipped with a warning."""
    root = Path(root)
    try:
        root_mtime = root.stat().st_mtime_ns
        folders = [p for p in root.iterdir() if p.is_dir() and USER_ID_RE.match(p.name)]
    except FileNotFoundError:  # A fresh install has no user-created pets directory yet.
        return []
    except OSError as exc:
        _log.warning("pets folder %s is unreadable: %s", root, exc)
        return []
    sig_parts: list[Any] = [root_mtime]
    for folder in sorted(folders, key=lambda p: p.name):
        sig_parts.append(
            (folder.name, _stat_mtime_size(folder / MANIFEST_NAME), _stat_mtime_size(folder))
        )
    sig = tuple(sig_parts)
    with _PET_CACHE_LOCK:
        cached = _CUSTOM_CACHE.get(root)
        if cached is not None and cached[0] == sig:
            return list(cached[1])
    manifests: list[AnyPetManifest] = []
    for folder in folders:
        try:
            manifests.append(read_manifest(folder, builtin=False))
        except PetManifestError as exc:
            _log.warning("user pet %r skipped: %s", folder.name, exc)
    manifests.sort(key=lambda m: (m.name.casefold(), m.id))
    with _PET_CACHE_LOCK:
        if len(_CUSTOM_CACHE) >= 16:
            _CUSTOM_CACHE.clear()
        _CUSTOM_CACHE[root] = (sig, tuple(manifests))
    return manifests


def list_pets(*, data_dir: Path | None = None) -> list[AnyPetManifest]:
    """Built-in pets (default first) followed by user pets. Never raises."""
    return _builtin_manifests() + list_custom(custom_root(data_dir))


def to_color_key(
    frame: Image.Image, scale: int, key: tuple[int, int, int] = COLOR_KEY
) -> Image.Image:
    """Scale ``frame`` by an integer factor onto a solid colour-key background.

    Returns an RGB image ``scale`` times the source size, scaled with
    nearest-neighbour so no pixel blends into the key. Transparent pixels
    become exactly ``key``; an opaque pixel that happens to equal ``key`` is
    nudged by one step so it stays visible.
    """
    if isinstance(scale, bool) or not isinstance(scale, int) or scale < 1:
        raise ValueError("scale must be a positive whole number")
    rgba = frame.convert("RGBA")
    alpha = rgba.getchannel("A").point(lambda v: 255 if v >= ALPHA_THRESHOLD else 0)
    rgb = rgba.convert("RGB")
    key_mask = _exact_color_mask(rgb, key, alpha)
    if key_mask.getbbox() is not None:
        rgb.paste(_nudged(key), mask=key_mask)
    out = Image.new("RGB", rgba.size, key)
    out.paste(rgb, mask=alpha)
    if scale == 1:
        return out
    width, height = out.size
    return out.resize((width * scale, height * scale), Image.Resampling.NEAREST)


def _nudged(key: tuple[int, int, int]) -> tuple[int, int, int]:
    """The nearest colour that is not ``key``: every lit channel one step darker.

    ``#FF00FF`` becomes ``#FE00FE`` (docs/pets.md); a black key becomes
    ``#010101``.
    """
    nudged = tuple(v - 1 if v > 0 else 0 for v in key)
    if nudged == tuple(key):
        return (1, 1, 1)
    return nudged  # type: ignore[return-value]


def _exact_color_mask(
    image: Image.Image, color: tuple[int, int, int], alpha: Image.Image
) -> Image.Image:
    """An ``L`` mask: 255 where ``image`` is exactly ``color`` and ``alpha`` is opaque."""
    mask = alpha
    for channel, value in zip(image.convert("RGB").split(), color, strict=True):
        hit = channel.point(lambda v, value=value: 255 if v == value else 0)
        mask = ImageChops.multiply(mask, hit)
    return mask
