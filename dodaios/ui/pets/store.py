"""User-created pets under ``<DATA_DIR>/pets`` (``docs/pets.md``).

An upload is untrusted: the sheet is decoded with Pillow, checked against the
format's limits and RE-ENCODED, so the raw upload bytes never reach the disk.
Each pet is staged in a hidden folder and moved into place with one rename,
so a crash never leaves a half-written pet that the loader would list.
"""

from __future__ import annotations

import io
import json
import logging
import os
import secrets
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from PIL import Image, ImageOps

from dodaios.ui.pets.loader import MANIFEST_NAME, AnyPetManifest, list_custom, normalize_sheet
from dodaios.ui.pets.manifest import (
    MAX_SHEET_BYTES,
    USER_ID_RE,
    PetManifest,
    PetManifestError,
    check_cells,
    check_sheet_size,
    parse_manifest,
)
from dodaios.ui.pets.motion import (
    MAX_CLIP_BYTES,
    MAX_CLIPS,
    MAX_POSTER_EDGE,
    MAX_POSTER_UPLOAD_BYTES,
    MOTION_FORMAT,
    MOTION_GESTURES,
    POSTER_NAME,
    MotionManifest,
    clean_clip_label,
    parse_motion_manifest,
    sniff_clip,
)
from dodaios.ui.pets.states import (
    FRAME_SIZES,
    MAX_FRAMES_PER_STATE,
    ONE_SHOT_STATES,
    PET_FORMAT,
    PET_STATES,
)

_log = logging.getLogger(__name__)
_motion_edit_lock = threading.RLock()

SHEET_NAME = "sheet.png"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MAX_MANIFEST_CHARS = 64 * 1024

#: Upper bound of user-created pets. Each one is up to 2 MB on disk, and the
#: settings grid shows them all; a cap keeps a scripted upload loop from
#: filling the data directory.
MAX_USER_PETS = 50

_STAGING_PREFIX = ".staging-"
#: A staging folder older than this is debris from a crash mid-save.
_STALE_STAGING_S = 3600.0

#: The frame size tried first when an upload does not name one (the template's).
_PREFERRED_FRAME_SIZE = 48

#: Image formats a poster upload may use.
_POSTER_FORMATS = frozenset({"PNG", "JPEG", "WEBP"})
#: Pixel ceiling of a poster before it is decoded (a 6000 x 6000 photo).
_MAX_POSTER_PIXELS = 36_000_000

#: Frame rate of an inferred animation, per state; unnamed states use 8.
_DEFAULT_FPS: dict[str, int] = {"idle": 4, "sleeping": 2}
_ACTIVE_FPS = 8


class PetStore:
    """Create, list and delete user pets in one folder."""

    MAX_SHEET_BYTES = MAX_SHEET_BYTES

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def list(self) -> list[AnyPetManifest]:
        """Every valid user pet; broken ones are skipped with a warning."""
        self._sweep_stale_staging()
        return list_custom(self.root)

    def count(self) -> int:
        """How many user pets exist (folders with a manifest), without decoding them."""
        if not self.root.is_dir():
            return 0
        try:
            return sum(
                1
                for entry in self.root.iterdir()
                if USER_ID_RE.match(entry.name) and (entry / MANIFEST_NAME).is_file()
            )
        except OSError as exc:
            _log.warning("could not count user pets in %s: %s", self.root, exc)
            return 0

    def directory(self, pet_id: str) -> Path | None:
        """The folder of an existing user pet, or ``None``."""
        if not isinstance(pet_id, str) or not USER_ID_RE.match(pet_id):
            return None
        folder = self.root / pet_id
        return folder if (folder / MANIFEST_NAME).is_file() else None

    def add(
        self,
        *,
        sheet_bytes: bytes,
        name: str,
        description: str,
        manifest_json: str | None = None,
        frame_size: int | None = None,
    ) -> PetManifest:
        """Validate an upload, store it as a new pet and return its manifest.

        Without ``manifest_json`` the rows are read in ``PET_STATES`` order and
        each row's frame count is its run of non-empty cells from the left.
        Raises :class:`PetManifestError` with a user-readable message.
        """
        if self.count() >= MAX_USER_PETS:
            raise PetManifestError(
                f"You already have {MAX_USER_PETS} pets. Delete one to add another."
            )
        sheet = _decode_sheet(sheet_bytes)
        width, height = sheet.size
        pet_id = "u" + secrets.token_hex(8)

        data: dict = {}
        if manifest_json is not None and manifest_json.strip():
            data = _manifest_data(manifest_json)
            # An upload is ONE sheet: idle acts would point at a file that
            # never arrives, so they are dropped rather than rejected.
            data.pop("acts", None)
            data.pop("acts_sheet", None)
            if frame_size is None and "frame_size" in data:
                frame_size = data["frame_size"]
        size = _pick_frame_size(width, height, frame_size)
        if "animations" not in data:
            data["animations"] = _infer_animations(sheet, size)
        # The form fields win; an uploaded pet.json fills in what they leave empty.
        if isinstance(name, str) and name.strip():
            data["name"] = name
        if isinstance(description, str) and description.strip():
            data["description"] = description
        data.update(
            {
                "format": PET_FORMAT,
                "id": pet_id,
                "frame_size": size,
                "sheet": SHEET_NAME,
            }
        )
        manifest = parse_manifest(data, builtin=False)
        check_cells(manifest, width, height)
        self._write(manifest, sheet)
        return manifest

    def delete(self, pet_id: str) -> bool:
        """Remove a user pet. Only ``u…`` ids; never touches anything outside the root."""
        if not isinstance(pet_id, str) or not USER_ID_RE.match(pet_id):
            return False
        folder = self.root / pet_id
        try:
            if folder.is_symlink():
                # A link planted in the pets folder: drop the link, never its target.
                folder.unlink()
                return True
            if not folder.is_dir():
                return False
            if folder.resolve().parent != self.root.resolve():
                return False
            shutil.rmtree(folder)
        except OSError as exc:
            _log.warning("could not delete pet %r: %s", pet_id, exc)
            return False
        return True

    # -- internals ------------------------------------------------------

    def _sweep_stale_staging(self, *, now: float | None = None) -> None:
        """Remove staging folders a crash left behind (older than an hour).

        A fresh one belongs to a save in progress (another thread, another
        request), so only old ones go.
        """
        if not self.root.is_dir():
            return
        cutoff = (time.time() if now is None else now) - _STALE_STAGING_S
        try:
            entries = list(self.root.iterdir())
        except OSError as exc:
            _log.debug("staging sweep skipped for %s: %s", self.root, exc)
            return
        for entry in entries:
            if not entry.name.startswith(_STAGING_PREFIX):
                continue
            try:
                if entry.is_symlink() or not entry.is_dir():
                    continue
                if entry.stat().st_mtime >= cutoff:
                    continue
                shutil.rmtree(entry)
                _log.info("removed a stale pet staging folder %s", entry.name)
            except OSError as exc:
                _log.debug("could not remove stale staging folder %s: %s", entry, exc)

    def _write(self, manifest: PetManifest, sheet: Image.Image) -> None:
        self._write_files(manifest.id, manifest.to_json(), {SHEET_NAME: _encode_png(sheet)})

    def _write_files(self, pet_id: str, manifest_data: dict, files: dict[str, bytes]) -> None:
        """Stage ``files`` and ``pet.json`` in a hidden folder, then move it into place."""
        self.root.mkdir(parents=True, exist_ok=True)
        self._sweep_stale_staging()
        staging = Path(tempfile.mkdtemp(prefix=_STAGING_PREFIX, dir=self.root))
        try:
            for name, payload in files.items():
                _write_atomic(staging / name, payload)
            text = json.dumps(manifest_data, indent=2, ensure_ascii=False) + "\n"
            _write_atomic(staging / MANIFEST_NAME, text.encode("utf-8"))
            _replace_with_retry(staging, self.root / pet_id)
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise PetManifestError("The pet could not be saved.") from exc

    def add_motion(
        self,
        *,
        poster_bytes: bytes,
        clips: Sequence[bytes],
        motions_json: str,
        name: str,
        description: str,
    ) -> MotionManifest:
        """Validate a motion upload, store it as a new pet and return its manifest.

        ``motions_json`` is the mapping the person chose: ``{"motions":
        {state: {"clip": index, "loop"?, "max_ms"?, "focal"?, "zoom"?}},
        "focal"?, "zoom"?, "frame"?, "min_motion_px"?}``. A clip is referred
        to by its position in ``clips``; only the clips a state uses are
        stored, under names the store picks (never the uploaded file name).
        The poster is decoded and re-encoded as PNG; a clip is checked to be
        an MP4 or WebM container within its size cap and stored as sent
        (the app has no video encoder), then served only as that media type.
        """
        if self.count() >= MAX_USER_PETS:
            raise PetManifestError(
                f"You already have {MAX_USER_PETS} pets. Delete one to add another."
            )
        poster = _encode_png(_decode_poster(poster_bytes))
        if len(poster) > MAX_SHEET_BYTES:
            raise PetManifestError("The poster image is too detailed to store.")
        if len(clips) > MAX_CLIPS:
            raise PetManifestError(f"A pet can use at most {MAX_CLIPS} clips.")
        request = _manifest_data(motions_json)
        raw_motions, raw_gestures, raw_idle_variants = _motion_request(request)

        files: dict[str, bytes] = {POSTER_NAME: poster}
        names: dict[int, str] = {}

        def uploaded_clip(raw: dict, where: str) -> str:
            index = raw.get("clip")
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(clips):
                raise PetManifestError(f"{where} names a clip that was not uploaded.")
            if index not in names:
                ext = _check_clip(clips[index], index)
                names[index] = f"clip-{index}{ext}"
                files[names[index]] = bytes(clips[index])
            return names[index]

        motions, gestures, idle_variants, labels = _motion_clips(
            raw_motions,
            raw_gestures,
            raw_idle_variants,
            uploaded_clip,
            variant_scalars=(int,),
            variant_error="'idle_variants' entries must name an uploaded clip.",
        )

        pet_id = "u" + secrets.token_hex(8)
        data = _motion_manifest_data(
            request,
            pet_id=pet_id,
            name=name,
            description=description,
            poster=POSTER_NAME,
            motions=motions,
            gestures=gestures,
            idle_variants=idle_variants,
            labels=labels,
        )
        manifest = parse_motion_manifest(data, builtin=False)
        self._write_files(manifest.id, manifest.to_json(), files)
        return manifest

    def update_motion(
        self,
        pet_id: str,
        *,
        poster_bytes: bytes | None,
        clips: Sequence[bytes],
        motions_json: str,
        name: str,
        description: str,
    ) -> MotionManifest:
        """Replace a user's motion pet, retaining only referenced existing media.

        Existing clips are named by their validated manifest filename; integers
        refer to newly uploaded clips. New media gets unique names and the
        manifest is replaced last, so readers always see a complete pet.
        """
        from dodaios.ui.pets.loader import read_manifest

        with _motion_edit_lock:
            folder = self.directory(pet_id)
            if folder is None:
                raise PetManifestError("Unknown pet.")
            current = read_manifest(folder, builtin=False)
            if not isinstance(current, MotionManifest):
                raise PetManifestError("Only a motion pet can be edited here.")
            if len(clips) > MAX_CLIPS:
                raise PetManifestError(f"A pet can use at most {MAX_CLIPS} clips.")
            request = _manifest_data(motions_json)
            raw_motions, raw_gestures, raw_idle_variants = _motion_request(request)

            poster_name, motions, gestures, idle_variants, new_files, labels = _motion_edit_plan(
                current, raw_motions, raw_gestures, raw_idle_variants, poster_bytes, clips
            )
            data = _motion_manifest_data(
                request,
                pet_id=pet_id,
                name=name,
                description=description,
                poster=poster_name,
                motions=motions,
                gestures=gestures,
                idle_variants=idle_variants,
                labels=labels,
            )
            updated = parse_motion_manifest(data, builtin=False)
            _publish_motion_edit(folder, updated, new_files)
            _prune_motion_media(folder, updated)
            return updated


def _motion_edit_plan(
    current: MotionManifest,
    raw_motions: dict,
    raw_gestures: dict | None,
    raw_idle_variants: list | None,
    poster_bytes: bytes | None,
    clips: Sequence[bytes],
) -> tuple[str, dict[str, dict], dict[str, dict], list[str], dict[str, bytes], dict[str, str]]:
    """Resolve an edit request into poster name, entries, new files and labels.

    Existing clips are named by their validated manifest filename; integers
    refer to newly uploaded clips, which get unique names under one nonce.
    A state's or gesture's ``label`` names its clip for the person; a kept
    clip without one keeps the label it had, so an edit never forgets which
    clip is which.
    """
    existing = (
        {spec.file for spec in current.motions.values()}
        | {spec.file for spec in current.gestures.values()}
        | set(current.idle_variants)
    )
    new_files: dict[str, bytes] = {}
    nonce = secrets.token_hex(6)
    poster_name = current.poster
    if poster_bytes is not None:
        poster = _encode_png(_decode_poster(poster_bytes))
        if len(poster) > MAX_SHEET_BYTES:
            raise PetManifestError("The poster image is too detailed to store.")
        poster_name = f"poster-{nonce}.png"
        new_files[poster_name] = poster
    names: dict[int, str] = {}

    def resolve(raw: dict, where: str) -> str:
        ref = raw.get("clip")
        if isinstance(ref, str) and ref in existing:
            return ref
        if isinstance(ref, int) and not isinstance(ref, bool) and 0 <= ref < len(clips):
            if ref not in names:
                ext = _check_clip(clips[ref], ref)
                names[ref] = f"clip-{nonce}-{ref}{ext}"
                new_files[names[ref]] = bytes(clips[ref])
            return names[ref]
        raise PetManifestError(f"{where} names a clip that is not in this pet.")

    motions, gestures, idle_variants, labels = _motion_clips(
        raw_motions,
        raw_gestures,
        raw_idle_variants,
        resolve,
        variant_scalars=(str, int),
        variant_error="'idle_variants' entries must name a clip in this pet.",
    )

    used = (
        {entry["file"] for entry in motions.values()}
        | {entry["file"] for entry in gestures.values()}
        | set(idle_variants)
    )
    for filename in used:
        if filename not in labels and filename in current.clip_labels:
            labels[filename] = current.clip_labels[filename]
    return poster_name, motions, gestures, idle_variants, new_files, labels


def _motion_request(request: dict) -> tuple[dict, dict | None, list | None]:
    """The ``motions`` mapping plus the optional ``gestures``/``idle_variants`` picks."""
    raw_motions = request.get("motions")
    if not isinstance(raw_motions, dict) or not raw_motions:
        raise PetManifestError("Choose a clip for at least the idle state.")
    raw_gestures = request.get("gestures")
    if raw_gestures is not None and not isinstance(raw_gestures, dict):
        raise PetManifestError("'gestures' must map gesture names to clips.")
    raw_idle_variants = request.get("idle_variants")
    if raw_idle_variants is not None and not isinstance(raw_idle_variants, list):
        raise PetManifestError("'idle_variants' must be a list of clip choices.")
    return raw_motions, raw_gestures, raw_idle_variants


def _motion_manifest_data(
    request: dict,
    *,
    pet_id: str,
    name: str,
    description: str,
    poster: str,
    motions: dict[str, dict],
    gestures: dict[str, dict],
    idle_variants: list[str],
    labels: dict[str, str],
) -> dict:
    """The ``pet.json`` body for a motion pet: request-level framing plus the resolved clips."""
    data = {
        key: request[key]
        for key in ("focal", "zoom", "frame", "min_motion_px")
        if key in request
    }
    data.update(
        {
            "format": MOTION_FORMAT,
            "id": pet_id,
            "name": name,
            "description": description,
            "poster": poster,
            "motions": motions,
            "gestures": gestures,
            "idle_variants": idle_variants,
            "clip_labels": labels,
        }
    )
    return data


def _motion_clips(
    raw_motions: dict,
    raw_gestures: dict | None,
    raw_idle_variants: list | None,
    resolve: Callable[[dict, str], str],
    *,
    variant_scalars: tuple[type, ...],
    variant_error: str,
) -> tuple[dict[str, dict], dict[str, dict], list[str], dict[str, str]]:
    """Resolve state, gesture and idle-variant picks into manifest entries.

    ``resolve`` turns one request entry into its clip's file name (an upload
    on create, an existing file or an upload on edit). Returns the motions,
    gestures, ordered idle variants and the clip labels the request gave.
    """
    motions: dict[str, dict] = {}
    gestures: dict[str, dict] = {}
    idle_variants: list[str] = []
    labels: dict[str, str] = {}
    for state, raw in raw_motions.items():
        where = f"Motion '{state}'"
        if not isinstance(raw, dict):
            raise PetManifestError(f"{where} must be an object with a 'clip'.")
        filename = resolve(raw, where)
        _take_label(labels, filename, raw)
        motions[str(state)] = _motion_entry(raw, filename)
    for name, raw in (raw_gestures or {}).items():
        where = f"Gesture '{name}'"
        if name not in MOTION_GESTURES:
            raise PetManifestError(f"Unknown gesture '{name}'.")
        if not isinstance(raw, dict):
            raise PetManifestError(f"{where} must be an object with a 'clip'.")
        filename = resolve(raw, where)
        _take_label(labels, filename, raw)
        gestures[str(name)] = _motion_entry(raw, filename)
    for item in raw_idle_variants or []:
        wrapped = isinstance(item, variant_scalars) and not isinstance(item, bool)
        raw = {"clip": item} if wrapped else item
        if not isinstance(raw, dict):
            raise PetManifestError(variant_error)
        filename = resolve(raw, "Idle variant")
        _take_label(labels, filename, raw)
        if filename not in idle_variants:
            idle_variants.append(filename)
    return motions, gestures, idle_variants, labels


def _motion_entry(raw: dict, filename: str) -> dict:
    """A request's state entry as a manifest entry: the clip reference becomes a file."""
    entry = {key: value for key, value in raw.items() if key not in ("clip", "label")}
    entry["file"] = filename
    return entry


def _take_label(labels: dict[str, str], filename: str, raw: dict) -> None:
    """Record the first usable ``label`` a state gives ``filename``."""
    label = clean_clip_label(raw.get("label"))
    if label is not None:
        labels.setdefault(filename, label)


def _publish_motion_edit(
    folder: Path, updated: MotionManifest, new_files: dict[str, bytes]
) -> None:
    """Write new media then the manifest; roll back new files on failure."""
    written: list[Path] = []
    try:
        for filename, payload in new_files.items():
            target = folder / filename
            _write_atomic(target, payload)
            written.append(target)
        manifest_text = json.dumps(updated.to_json(), indent=2, ensure_ascii=False) + "\n"
        _write_atomic(folder / MANIFEST_NAME, manifest_text.encode("utf-8"))
    except OSError as exc:
        for target in written:
            target.unlink(missing_ok=True)
        raise PetManifestError("The pet could not be saved.") from exc


def _prune_motion_media(folder: Path, updated: MotionManifest) -> None:
    """Delete media the new manifest no longer references.

    A reader can keep playing a removed clip briefly on Windows. The
    manifest hides it immediately; a failed unlink is retried next edit.
    """
    keep = updated.files()
    for old in folder.iterdir():
        if old.name in keep or old.name == MANIFEST_NAME:
            continue
        if old.is_file() and (
            old.name == POSTER_NAME
            or old.name.startswith(("poster-", "clip-"))
        ):
            try:
                old.unlink()
            except OSError as exc:
                _log.warning("could not remove unused pet media %s: %s", old, exc)


#: Attempts and pause for the final rename. On Windows a virus scanner or the
#: search indexer briefly holds a file it just saw written, and renaming its
#: folder fails with "access denied" until it lets go.
_REPLACE_ATTEMPTS = 5
_REPLACE_PAUSE_S = 0.1


def _replace_with_retry(src: Path, dst: Path) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            _log.debug("pet folder rename held by another process, retrying: %s", src)
            time.sleep(_REPLACE_PAUSE_S * (attempt + 1))


def _decode_sheet(sheet_bytes: bytes) -> Image.Image:
    if not isinstance(sheet_bytes, bytes | bytearray) or not sheet_bytes:
        raise PetManifestError("The sprite sheet is empty.")
    if len(sheet_bytes) > MAX_SHEET_BYTES:
        raise PetManifestError("The sprite sheet is larger than 2 MB.")
    if not bytes(sheet_bytes[:8]) == _PNG_SIGNATURE:
        raise PetManifestError("The sprite sheet must be a PNG image.")
    try:
        with Image.open(io.BytesIO(sheet_bytes)) as probe:
            if probe.format != "PNG":
                raise PetManifestError("The sprite sheet must be a PNG image.")
            # Size comes from the header: reject a huge sheet before decoding it.
            check_sheet_size(*probe.size)
            probe.load()
            return normalize_sheet(probe)
    except PetManifestError:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise PetManifestError("The sprite sheet could not be read as a PNG.") from exc


def _decode_poster(poster_bytes: bytes) -> Image.Image:
    """The poster as RGBA, upright and at most ``MAX_POSTER_EDGE`` on its long side."""
    if not isinstance(poster_bytes, bytes | bytearray) or not poster_bytes:
        raise PetManifestError("The poster image is empty.")
    if len(poster_bytes) > MAX_POSTER_UPLOAD_BYTES:
        raise PetManifestError("The poster image is larger than 8 MB.")
    try:
        with Image.open(io.BytesIO(poster_bytes)) as probe:
            if probe.format not in _POSTER_FORMATS:
                raise PetManifestError("The poster must be a PNG, JPEG or WebP image.")
            width, height = probe.size
            if width < 1 or height < 1 or width * height > _MAX_POSTER_PIXELS:
                raise PetManifestError("The poster image is too large.")
            probe.load()
            image = ImageOps.exif_transpose(probe).convert("RGBA")
    except PetManifestError:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise PetManifestError("The poster could not be read as an image.") from exc
    image.thumbnail((MAX_POSTER_EDGE, MAX_POSTER_EDGE), Image.Resampling.LANCZOS)
    return image


def _check_clip(payload: bytes, index: int) -> str:
    """The extension of an uploaded clip, after checking its size and container."""
    if not isinstance(payload, bytes | bytearray) or not payload:
        raise PetManifestError(f"Clip {index + 1} is empty.")
    if len(payload) > MAX_CLIP_BYTES:
        raise PetManifestError(f"Clip {index + 1} is larger than 8 MB.")
    ext = sniff_clip(bytes(payload[:16]))
    if ext is None:
        raise PetManifestError(f"Clip {index + 1} must be an MP4 or WebM video.")
    return ext


def _manifest_data(manifest_json: str) -> dict:
    if len(manifest_json) > _MAX_MANIFEST_CHARS:
        raise PetManifestError("pet.json is too large.")
    try:
        data = json.loads(manifest_json)
    except json.JSONDecodeError as exc:
        raise PetManifestError("pet.json is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise PetManifestError("pet.json must be a JSON object.")
    return data


def _pick_frame_size(width: int, height: int, requested: object) -> int:
    """The cell size for a ``width x height`` sheet; the grid must divide it exactly."""
    if requested is not None:
        if (
            not isinstance(requested, int)
            or isinstance(requested, bool)
            or requested not in FRAME_SIZES
        ):
            sizes = ", ".join(str(size) for size in FRAME_SIZES)
            raise PetManifestError(f"'frame_size' must be one of {sizes}.")
        if width % requested or height % requested:
            raise PetManifestError(
                f"The sheet is not a grid of {requested} x {requested} pixel cells."
            )
        return requested
    fitting = [
        size
        for size in FRAME_SIZES
        if width % size == 0
        and height % size == 0
        and width // size <= MAX_FRAMES_PER_STATE
        and height // size <= len(PET_STATES)
    ]
    if not fitting:
        sizes = ", ".join(str(size) for size in FRAME_SIZES)
        raise PetManifestError(
            f"The sheet is not a grid of {sizes} pixel cells with at most "
            f"{MAX_FRAMES_PER_STATE} columns and {len(PET_STATES)} rows."
        )
    return _PREFERRED_FRAME_SIZE if _PREFERRED_FRAME_SIZE in fitting else max(fitting)


def _infer_animations(sheet: Image.Image, size: int) -> dict[str, dict]:
    """Read rows in ``PET_STATES`` order; frames = leading run of non-empty cells."""
    alpha = sheet.getchannel("A")
    columns = min(sheet.width // size, MAX_FRAMES_PER_STATE)
    rows = min(sheet.height // size, len(PET_STATES))
    animations: dict[str, dict] = {}
    for row, state in enumerate(PET_STATES[:rows]):
        frames = 0
        for col in range(columns):
            box = (col * size, row * size, (col + 1) * size, (row + 1) * size)
            if alpha.crop(box).getbbox() is None:
                break
            frames += 1
        if frames:
            animations[state] = {
                "row": row,
                "frames": frames,
                "fps": _DEFAULT_FPS.get(state, _ACTIVE_FPS),
                "loop": state not in ONE_SHOT_STATES,
            }
    if "idle" not in animations:
        raise PetManifestError("The first row (idle) is empty.")
    return animations


def _encode_png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _write_atomic(path: Path, payload: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
