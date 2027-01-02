"""Motion pets: a pet drawn from a still poster and short video clips.

A sprite pet (``jarvis-pet/1``) is a pixel sheet with one row per state. A
motion pet (``jarvis-motion/1``, ``docs/pets.md``) is the same idea for
footage: a poster image plus video clips, and a table that maps each pet
state to a clip. The mapping is data, never code, so any character and any
set of clips fits: a clip may serve several states, a state may be left out
(it borrows through ``STATE_FALLBACKS`` like a missing sprite row), and only
``idle`` is required.

This module owns the rules a motion manifest must satisfy on its own; the
loader checks that the files it names exist, and the store validates the
uploaded bytes. Every rejection is a :class:`PetManifestError` whose message
reaches the settings page verbatim.

A motion pet is private by construction: only user-created ids (``u…``) may
use the format, and user pets live in the app's data directory, never in
the repository or a release.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from dodaios.ui.pets.manifest import (
    USER_ID_RE,
    PetManifestError,
    parse_label,
    resolve_state,
)
from dodaios.ui.pets.states import NO_PET_ID, ONE_SHOT_STATES, PET_STATES

#: Manifest format tag of a motion pet.
MOTION_FORMAT = "jarvis-motion/1"

#: Initial poster name; replacements use a versioned name to keep cache safe.
POSTER_NAME = "poster.png"
POSTER_NAME_RE = re.compile(r"^poster(?:-[0-9a-f]{12})?\.png$")

#: A clip is a plain file name inside the pet folder, never a path.
CLIP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\.(mp4|webm)$")

#: Media type of each clip extension the app serves.
CLIP_MEDIA_TYPES: Mapping[str, str] = MappingProxyType(
    {".mp4": "video/mp4", ".webm": "video/webm"}
)

#: Largest clip file, and the most clips one pet may carry.
MAX_CLIP_BYTES = 8 * 1024 * 1024
MAX_CLIPS = len(PET_STATES)

#: Largest poster upload (before re-encoding) and the poster edge it is
#: scaled down to.
MAX_POSTER_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_POSTER_EDGE = 512

#: A one-shot clip is cut at ``max_ms``; without one it is cut here, so a
#: long clip never holds a one-shot state forever (spec NFR-02).
DEFAULT_ONE_SHOT_MAX_MS = 6000
MIN_MAX_MS = 300
MAX_MAX_MS = 30000

#: Below this many CSS pixels a mark shows the poster instead of a clip,
#: unless the manifest says otherwise. Small marks stay legible and a long
#: chat does not decode a video per line.
DEFAULT_MIN_MOTION_PX = 32
MAX_MIN_MOTION_PX = 512

#: How a mark frames the footage.
FRAMES: tuple[str, ...] = ("circle", "rounded", "square")
DEFAULT_FRAME = "circle"

MAX_ZOOM = 4.0

#: A clip's display name: the file name the person uploaded (or typed). The
#: stored file keeps the name the store picked; the label only tells the
#: person which clip is which, so it is never used as a path.
MAX_CLIP_LABEL = 80

#: Optional one-shot clips a motion pet may carry for the presence gestures
#: (docs/features/assistant-presence/spec.md FR-08/FR-12). They are not pet
#: states: a sprite pet never has them, and a motion pet without one borrows
#: the gesture's fallback row on the frontend.
MOTION_GESTURES: tuple[str, ...] = (
    "greet",
    "nod",
    "celebrate",
    "concern",
    "curious",
    "perk",
)


@dataclass(frozen=True)
class Framing:
    """Which part of the footage a square mark shows.

    ``focal`` is the point kept in view, as fractions of width and height;
    ``zoom`` enlarges the footage around it (1 = the whole short edge).
    """

    focal: tuple[float, float] = (0.5, 0.5)
    zoom: float = 1.0

    def to_json(self) -> dict:
        return {"focal": [self.focal[0], self.focal[1]], "zoom": self.zoom}


@dataclass(frozen=True)
class MotionSpec:
    """One state's clip: the file, whether it loops, and how it is framed."""

    file: str
    loop: bool
    #: Cut-off of a one-shot clip in milliseconds; ``None`` for a loop.
    max_ms: int | None
    #: Framing for this clip only; ``None`` uses the pet's own.
    framing: Framing | None = None


@dataclass(frozen=True)
class MotionManifest:
    """A validated motion ``pet.json``.

    ``motions`` holds only the states the file declares; :meth:`spec_for`
    resolves a missing state through ``STATE_FALLBACKS``.
    """

    id: str
    name: str
    description: str
    poster: str
    motions: Mapping[str, MotionSpec]
    framing: Framing = Framing()
    frame: str = DEFAULT_FRAME
    min_motion_px: int = DEFAULT_MIN_MOTION_PX
    builtin: bool = False
    #: Optional one-shot clips for the presence gestures, by gesture name.
    gestures: Mapping[str, MotionSpec] = field(default_factory=lambda: MappingProxyType({}))
    #: Extra one-shot clips the idle face may play now and then (FR-13).
    idle_variants: tuple[str, ...] = ()
    #: Display name of each stored clip file; a file without one shows its name.
    clip_labels: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    kind = "motion"

    def spec_for(self, state: str) -> tuple[str, MotionSpec]:
        """Return ``(resolved_state, spec)`` for ``state`` (see ``PetManifest.spec_for``)."""
        resolved = resolve_state(state, self.motions)
        return resolved, self.motions[resolved]

    def files(self) -> tuple[str, ...]:
        """Every file the pet folder must hold: the poster, then each clip once."""
        clips = sorted(
            {spec.file for spec in self.motions.values()}
            | {spec.file for spec in self.gestures.values()}
            | set(self.idle_variants)
        )
        return (self.poster, *clips)

    def to_json(self) -> dict:
        """The ``pet.json`` shape (``builtin`` is not part of the file)."""
        return {
            "format": MOTION_FORMAT,
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "poster": self.poster,
            "frame": self.frame,
            "min_motion_px": self.min_motion_px,
            **self.framing.to_json(),
            "motions": {
                state: motion_json(spec)
                for state in PET_STATES
                if (spec := self.motions.get(state)) is not None
            },
            **(
                {
                    "gestures": {
                        name: gesture_json(spec)
                        for name in MOTION_GESTURES
                        if (spec := self.gestures.get(name)) is not None
                    }
                }
                if self.gestures
                else {}
            ),
            **({"idle_variants": list(self.idle_variants)} if self.idle_variants else {}),
            **(
                {"clip_labels": {file: self.clip_labels[file] for file in sorted(self.clip_labels)}}
                if self.clip_labels
                else {}
            ),
        }

    def label_for(self, file: str) -> str:
        """The name the person knows ``file`` by: its label, else the stored name."""
        return self.clip_labels.get(file) or file


def clean_clip_label(value: object) -> str | None:
    """A display label from untrusted text, or ``None`` when nothing usable is left.

    Control and format characters are dropped, runs of whitespace collapse to
    one space, and the result is cut to ``MAX_CLIP_LABEL`` characters. Lenient
    on purpose: a label comes from a file name the person did not type for us.
    """
    if not isinstance(value, str):
        return None
    kept = "".join(
        " " if ch.isspace() else ch
        for ch in value
        if ch.isspace() or unicodedata.category(ch)[0] != "C"
    )
    label = " ".join(kept.split())[:MAX_CLIP_LABEL].strip()
    return label or None


def motion_json(spec: MotionSpec) -> dict:
    """One state's clip as it is written to ``pet.json``."""
    out: dict = {"file": spec.file, "loop": spec.loop}
    if spec.max_ms is not None:
        out["max_ms"] = spec.max_ms
    if spec.framing is not None:
        out.update(spec.framing.to_json())
    return out


def gesture_json(spec: MotionSpec) -> dict:
    """One gesture clip as it is written to ``pet.json`` (always one-shot)."""
    out: dict = {"file": spec.file}
    if spec.max_ms is not None:
        out["max_ms"] = spec.max_ms
    if spec.framing is not None:
        out.update(spec.framing.to_json())
    return out


def is_motion_data(data: object) -> bool:
    """Whether a decoded ``pet.json`` declares the motion format."""
    return isinstance(data, Mapping) and data.get("format") == MOTION_FORMAT


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _parse_framing(raw: Mapping, where: str, *, default: Framing | None) -> Framing | None:
    """``focal`` and ``zoom`` from ``raw``; ``default`` when neither is present."""
    if "focal" not in raw and "zoom" not in raw:
        return default
    base = default or Framing()
    focal = base.focal
    if "focal" in raw:
        value = raw["focal"]
        if not isinstance(value, list | tuple) or len(value) != 2:
            raise PetManifestError(f"{where}: 'focal' must be two numbers between 0 and 1.")
        x, y = _number(value[0]), _number(value[1])
        if x is None or y is None or not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise PetManifestError(f"{where}: 'focal' must be two numbers between 0 and 1.")
        focal = (round(x, 4), round(y, 4))
    zoom = base.zoom
    if "zoom" in raw:
        value = _number(raw["zoom"])
        if value is None or not 1.0 <= value <= MAX_ZOOM:
            raise PetManifestError(f"{where}: 'zoom' must be between 1 and {MAX_ZOOM:g}.")
        zoom = round(value, 3)
    return Framing(focal=focal, zoom=zoom)


def _parse_motion(state: str, raw: object) -> MotionSpec:
    where = f"Motion '{state}'"
    if not isinstance(raw, Mapping):
        raise PetManifestError(f"{where} must be an object with a 'file'.")
    file = raw.get("file")
    if not isinstance(file, str) or not CLIP_NAME_RE.match(file):
        raise PetManifestError(
            f"{where}: 'file' must be an .mp4 or .webm file name inside the pet folder."
        )
    loop = raw.get("loop", state not in ONE_SHOT_STATES)
    if not isinstance(loop, bool):
        raise PetManifestError(f"{where}: 'loop' must be true or false.")
    max_ms: int | None = None
    if "max_ms" in raw:
        value = raw["max_ms"]
        if isinstance(value, bool) or not isinstance(value, int):
            raise PetManifestError(f"{where}: 'max_ms' must be a whole number.")
        if not MIN_MAX_MS <= value <= MAX_MAX_MS:
            raise PetManifestError(
                f"{where}: 'max_ms' must be between {MIN_MAX_MS} and {MAX_MAX_MS}."
            )
        max_ms = value
    if loop:
        max_ms = None  # a loop runs until the state changes
    elif max_ms is None:
        max_ms = DEFAULT_ONE_SHOT_MAX_MS
    return MotionSpec(
        file=file,
        loop=loop,
        max_ms=max_ms,
        framing=_parse_framing(raw, where, default=None),
    )


def _parse_gesture(name: str, raw: object) -> MotionSpec:
    """One presence gesture: a one-shot clip with the same framing rules."""
    where = f"Gesture '{name}'"
    if not isinstance(raw, Mapping):
        raise PetManifestError(f"{where} must be an object with a 'file'.")
    file = raw.get("file")
    if not isinstance(file, str) or not CLIP_NAME_RE.match(file):
        raise PetManifestError(
            f"{where}: 'file' must be an .mp4 or .webm file name inside the pet folder."
        )
    loop = raw.get("loop", False)
    if loop is not False:
        raise PetManifestError(f"{where}: 'loop' must be false for a gesture.")
    max_ms: int | None = None
    if "max_ms" in raw:
        value = raw["max_ms"]
        if isinstance(value, bool) or not isinstance(value, int):
            raise PetManifestError(f"{where}: 'max_ms' must be a whole number.")
        if not MIN_MAX_MS <= value <= MAX_MAX_MS:
            raise PetManifestError(
                f"{where}: 'max_ms' must be between {MIN_MAX_MS} and {MAX_MAX_MS}."
            )
        max_ms = value
    if max_ms is None:
        max_ms = DEFAULT_ONE_SHOT_MAX_MS
    return MotionSpec(
        file=file,
        loop=False,
        max_ms=max_ms,
        framing=_parse_framing(raw, where, default=None),
    )


def _parse_gestures(raw: object) -> dict[str, MotionSpec]:
    """``gestures``: known names only; absent means the pet borrows fallbacks."""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise PetManifestError("'gestures' must map gesture names to clips.")
    unknown = sorted(str(key) for key in raw if key not in MOTION_GESTURES)
    if unknown:
        raise PetManifestError(f"Unknown gesture '{unknown[0]}'.")
    return {name: _parse_gesture(name, raw[name]) for name in MOTION_GESTURES if name in raw}


def _parse_idle_variants(raw: object) -> tuple[str, ...]:
    """``idle_variants``: clip file names the idle face may play once, in order."""
    if raw is None:
        return ()
    if not isinstance(raw, list | tuple):
        raise PetManifestError("'idle_variants' must be a list of clip file names.")
    variants: list[str] = []
    for value in raw:
        if not isinstance(value, str) or not CLIP_NAME_RE.match(value):
            raise PetManifestError(
                "'idle_variants' entries must be .mp4 or .webm file names inside the pet folder."
            )
        if value not in variants:
            variants.append(value)
    return tuple(variants)


def parse_motion_manifest(data: object, *, builtin: bool) -> MotionManifest:
    """Validate a decoded motion ``pet.json`` and return the manifest.

    Only user-created pets may be motion pets (``builtin`` must be false):
    footage of a person is the user's own and never ships with the app.
    """
    if not isinstance(data, Mapping) or data.get("format") != MOTION_FORMAT:
        raise PetManifestError(f'pet.json must declare "format": "{MOTION_FORMAT}".')
    if builtin:
        raise PetManifestError("A built-in pet cannot be a motion pet.")

    pet_id = data.get("id")
    if not isinstance(pet_id, str) or pet_id == NO_PET_ID or not USER_ID_RE.match(pet_id):
        raise PetManifestError("A user pet id is 'u' followed by 16 hex digits.")
    name, description = parse_label(data)
    poster = data.get("poster")
    if not isinstance(poster, str) or not POSTER_NAME_RE.fullmatch(poster):
        raise PetManifestError("'poster' must be a safe PNG poster filename.")
    frame, min_motion_px = _parse_display(data)
    framing = _parse_framing(data, "The pet", default=Framing()) or Framing()
    motions = _parse_motions(data.get("motions"))
    gestures = _parse_gestures(data.get("gestures"))
    idle_variants = _parse_idle_variants(data.get("idle_variants"))
    labels = _parse_clip_labels(data.get("clip_labels"), motions, gestures, idle_variants)
    if len(_clip_files(motions, gestures, idle_variants)) > MAX_CLIPS:
        raise PetManifestError(f"A pet can use at most {MAX_CLIPS} clips.")

    return MotionManifest(
        id=pet_id,
        name=name,
        description=description,
        poster=poster,
        motions=MappingProxyType(motions),
        framing=framing,
        frame=frame,
        min_motion_px=min_motion_px,
        builtin=False,
        gestures=MappingProxyType(gestures),
        idle_variants=idle_variants,
        clip_labels=MappingProxyType(labels),
    )


def _clip_files(
    motions: Mapping[str, MotionSpec],
    gestures: Mapping[str, MotionSpec],
    idle_variants: tuple[str, ...],
) -> set[str]:
    return (
        {spec.file for spec in motions.values()}
        | {spec.file for spec in gestures.values()}
        | set(idle_variants)
    )


def _parse_clip_labels(
    raw: object,
    motions: Mapping[str, MotionSpec],
    gestures: Mapping[str, MotionSpec],
    idle_variants: tuple[str, ...],
) -> dict[str, str]:
    """``clip_labels``: optional display names, kept only for clips the pet uses.

    A label for a file nothing uses is dropped rather than refused, so a
    hand-edited manifest that unmaps a clip still loads.
    """
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise PetManifestError("'clip_labels' must map clip file names to names.")
    used = _clip_files(motions, gestures, idle_variants)
    labels: dict[str, str] = {}
    for file, value in raw.items():
        label = clean_clip_label(value)
        if file in used and label is not None:
            labels[file] = label
    return labels


def _parse_display(data: Mapping) -> tuple[str, int]:
    """The mark's shape and the smallest edge at which clips play."""
    frame = data.get("frame", DEFAULT_FRAME)
    if frame not in FRAMES:
        raise PetManifestError(f"'frame' must be one of {', '.join(FRAMES)}.")
    min_motion_px = data.get("min_motion_px", DEFAULT_MIN_MOTION_PX)
    if (
        isinstance(min_motion_px, bool)
        or not isinstance(min_motion_px, int)
        or not 0 <= min_motion_px <= MAX_MIN_MOTION_PX
    ):
        raise PetManifestError(
            f"'min_motion_px' must be a whole number between 0 and {MAX_MIN_MOTION_PX}."
        )
    return frame, min_motion_px


def _parse_motions(raw_motions: object) -> dict[str, MotionSpec]:
    """The state table: known states only, ``idle`` required, at most ``MAX_CLIPS`` files."""
    if not isinstance(raw_motions, Mapping) or not raw_motions:
        raise PetManifestError("pet.json needs a 'motions' object.")
    unknown = sorted(str(key) for key in raw_motions if key not in PET_STATES)
    if unknown:
        raise PetManifestError(f"Unknown animation state '{unknown[0]}'.")
    if "idle" not in raw_motions:
        raise PetManifestError("The 'idle' animation is required.")
    motions = {
        state: _parse_motion(state, raw_motions[state])
        for state in PET_STATES
        if state in raw_motions
    }
    if len({spec.file for spec in motions.values()}) > MAX_CLIPS:
        raise PetManifestError(f"A pet can use at most {MAX_CLIPS} clips.")
    return motions


def sniff_clip(head: bytes) -> str | None:
    """The clip extension the bytes start like (``.mp4`` / ``.webm``), else ``None``.

    An MP4 (ISO base media) file opens with a box whose type is ``ftyp``; a
    WebM file opens with the EBML magic. This only recognises the container:
    whether the browser can decode the stream is checked where it plays, and
    a clip that fails there falls back to the poster.
    """
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return ".mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return ".webm"
    return None
