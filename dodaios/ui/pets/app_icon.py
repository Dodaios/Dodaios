"""The active pet's face as the app icon (docs/pets.md, "The app icon").

When ``[ui] pet_app_icon`` is on, the running app shows the assistant's face
where it shows the product icon: the taskbar or Dock button, the title bar and
the tray. This module only makes the picture; ``dodaios.ui.app_icon``
decides when it applies and puts it on the windows.

The face is drawn the way the app draws the pet:

* a motion pet: its poster, cropped like ``framingStyle`` in
  ``lib/petMotion.ts`` (cover, then the pet's zoom around its focal point) and
  cut to the pet's frame (circle, rounded or square);
* a sprite pet: the first idle cell, enlarged with hard pixel edges.

Files are cached under ``<DATA_DIR>/app-icon/`` with a digest of the pet's
manifest and source image in the name, so an edited pet gets a new file and an
unchanged one is never redrawn. Pure Pillow, no OS-specific code.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

_log = logging.getLogger(__name__)

#: Edge of the master image every icon size is scaled from.
MASTER_PX = 256

#: Sizes written into the ``.ico`` (Windows picks per surface and DPI).
ICO_SIZES: tuple[int, ...] = (16, 20, 24, 32, 40, 48, 64, 128, 256)

#: The ``rounded`` frame's corner radius as a fraction of the edge (``rounded-[22%]``).
_ROUNDED_RADIUS = 0.22

#: Folder under the data directory that holds the generated icons.
CACHE_DIR_NAME = "app-icon"


@dataclass(frozen=True)
class PetAppIcon:
    """The generated icon files of one pet."""

    ico: Path
    png: Path


def cache_root(data_dir: Path | None = None) -> Path:
    """``<DATA_DIR>/app-icon``. Not created here."""
    if data_dir is None:
        from dodaios.core import config  # noqa: PLC0415 - scripts may run without it loaded

        data_dir = config.DATA_DIR
    return Path(data_dir) / CACHE_DIR_NAME


def crop_box(
    width: int, height: int, focal: tuple[float, float], zoom: float
) -> tuple[int, int, int, int]:
    """The square of a ``width`` x ``height`` image a framed mark shows.

    Same result as ``object-fit: cover`` with ``object-position`` at the focal
    point, then ``scale(zoom)`` around that point.
    """
    fx = min(max(focal[0], 0.0), 1.0)
    fy = min(max(focal[1], 0.0), 1.0)
    short = min(width, height)
    side = short / max(zoom, 1.0)
    left = fx * (width - short) + fx * (short - side)
    top = fy * (height - short) + fy * (short - side)
    return (round(left), round(top), round(left + side), round(top + side))


def _shape_mask(frame: str, size: int) -> Image.Image | None:
    """The alpha mask of a pet frame, or ``None`` for a square one."""
    if frame == "square":
        return None
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    if frame == "rounded":
        radius = round(size * _ROUNDED_RADIUS)
        draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    else:
        draw.ellipse((0, 0, size - 1, size - 1), fill=255)
    return mask


def _motion_face(pet_dir: Path, manifest: object) -> Image.Image:
    framing = manifest.framing  # type: ignore[attr-defined]
    with Image.open(pet_dir / manifest.poster) as raw:  # type: ignore[attr-defined]
        poster = raw.convert("RGBA")
    box = crop_box(poster.width, poster.height, framing.focal, framing.zoom)
    face = poster.crop(box).resize((MASTER_PX, MASTER_PX), Image.Resampling.LANCZOS)
    mask = _shape_mask(getattr(manifest, "frame", "circle"), MASTER_PX)
    if mask is not None:
        face.putalpha(Image.composite(face.getchannel("A"), Image.new("L", face.size, 0), mask))
    return face


def _sprite_face(pet_dir: Path, *, builtin: bool) -> Image.Image:
    from dodaios.ui.pets import loader  # noqa: PLC0415 - decodes the whole sheet

    cell = loader.load_pet(pet_dir, builtin=builtin).frames["idle"][0].convert("RGBA")
    bbox = cell.getchannel("A").getbbox() or (0, 0, cell.width, cell.height)
    cell = cell.crop(bbox)
    # Whole-number enlargement keeps pixel art crisp; the rest is margin.
    scale = max(1, MASTER_PX // max(cell.width, cell.height))
    big = cell.resize((cell.width * scale, cell.height * scale), Image.Resampling.NEAREST)
    face = Image.new("RGBA", (MASTER_PX, MASTER_PX), (0, 0, 0, 0))
    face.paste(big, ((MASTER_PX - big.width) // 2, (MASTER_PX - big.height) // 2), big)
    return face


def render_face(pet_dir: Path, manifest: object, *, builtin: bool) -> Image.Image:
    """The pet's face as a ``MASTER_PX`` square RGBA image."""
    if getattr(manifest, "kind", "sprite") == "motion":
        return _motion_face(pet_dir, manifest)
    return _sprite_face(pet_dir, builtin=builtin)


def _digest(pet_dir: Path, manifest: object) -> str:
    """Changes whenever the manifest or the image the face comes from changes."""
    source = manifest.poster if getattr(manifest, "kind", "sprite") == "motion" else manifest.sheet  # type: ignore[attr-defined]
    sha = hashlib.sha256()
    for name in ("pet.json", source):
        sha.update((pet_dir / name).read_bytes())
    return sha.hexdigest()[:12]


def _write_atomic(path: Path, save: object) -> None:
    fd, tmp = tempfile.mkstemp(prefix=path.stem, suffix=path.suffix, dir=path.parent)
    os.close(fd)
    try:
        save(tmp)  # type: ignore[operator]
        os.replace(tmp, path)
    except BaseException:  # broad-except: removes the temp file, then re-raises
        Path(tmp).unlink(missing_ok=True)
        raise


def _drop_stale(root: Path, pet_id: str, keep: set[Path]) -> None:
    for old in root.glob(f"{pet_id}-*"):
        if old not in keep:
            try:
                old.unlink()
            except OSError as exc:
                _log.debug("stale app icon %s not removed: %s", old, exc)


def pet_app_icon(pet_id: str, *, data_dir: Path | None = None) -> PetAppIcon | None:
    """The icon files for ``pet_id``, drawn on first use and cached.

    ``None`` when the pet does not exist or its image cannot be read; the
    caller then keeps the product icon. Never raises.
    """
    from dodaios.ui.pets import loader  # noqa: PLC0415

    try:
        found = loader.find_pet_dir(pet_id, data_dir=data_dir)
        if found is None:
            return None
        pet_dir, builtin = found
        manifest = loader.read_manifest(pet_dir, builtin=builtin)
        root = cache_root(data_dir)
        stem = f"{manifest.id}-{_digest(pet_dir, manifest)}"
        icon = PetAppIcon(ico=root / f"{stem}.ico", png=root / f"{stem}.png")
        if icon.ico.is_file() and icon.png.is_file():
            return icon
        root.mkdir(parents=True, exist_ok=True)
        face = render_face(pet_dir, manifest, builtin=builtin)
        _write_atomic(icon.png, lambda tmp: face.save(tmp, format="PNG"))
        sizes = [(s, s) for s in ICO_SIZES]
        _write_atomic(icon.ico, lambda tmp: face.save(tmp, format="ICO", sizes=sizes))
        _drop_stale(root, manifest.id, {icon.ico, icon.png})
        return icon
    except Exception as exc:  # noqa: BLE001  # broad-except: product icon stays; logged
        _log.warning("App icon for pet %r could not be made: %s", pet_id, exc)
        return None
