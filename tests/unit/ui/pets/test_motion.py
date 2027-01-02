"""Motion pets (``jarvis-motion/1``): manifest rules, the store, the loader.

Clips are synthetic container headers, never real footage: the backend only
recognises the container and the browser decides whether it can play it.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from dodaios.ui.pets import loader
from dodaios.ui.pets.manifest import PetManifestError
from dodaios.ui.pets.motion import (
    DEFAULT_MIN_MOTION_PX,
    DEFAULT_ONE_SHOT_MAX_MS,
    MAX_CLIP_BYTES,
    MAX_CLIP_LABEL,
    MAX_POSTER_EDGE,
    MOTION_FORMAT,
    POSTER_NAME,
    Framing,
    clean_clip_label,
    parse_motion_manifest,
    sniff_clip,
)
from dodaios.ui.pets.states import PET_STATES
from dodaios.ui.pets.store import PetStore

PET_ID = "u0123456789abcdef"

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 64
WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01" + b"\x00" * 64


def _poster(size: tuple[int, int] = (64, 48), fmt: str = "PNG") -> bytes:
    image = Image.new("RGB", size, (200, 180, 160))
    out = io.BytesIO()
    image.save(out, fmt)
    return out.getvalue()


def _data(**overrides: object) -> dict:
    data: dict = {
        "format": MOTION_FORMAT,
        "id": PET_ID,
        "name": "Face",
        "description": "A face.",
        "poster": POSTER_NAME,
        "motions": {"idle": {"file": "clip-0.mp4", "loop": True}},
    }
    data.update(overrides)
    return data


# -- manifest ---------------------------------------------------------------


def test_minimal_manifest_has_safe_defaults() -> None:
    manifest = parse_motion_manifest(_data(), builtin=False)
    assert manifest.kind == "motion"
    assert manifest.frame == "circle"
    assert manifest.min_motion_px == DEFAULT_MIN_MOTION_PX
    assert manifest.framing == Framing()
    assert manifest.files() == (POSTER_NAME, "clip-0.mp4")


def test_every_state_resolves_through_the_fallback_chain() -> None:
    manifest = parse_motion_manifest(
        _data(
            motions={
                "idle": {"file": "a.mp4"},
                "working": {"file": "b.webm"},
                "success": {"file": "c.mp4"},
            }
        ),
        builtin=False,
    )
    for state in PET_STATES:
        manifest.spec_for(state)  # never raises for a known state
    assert manifest.spec_for("searching") == ("working", manifest.motions["working"])
    assert manifest.spec_for("talking")[0] == "idle"
    with pytest.raises(KeyError):
        manifest.spec_for("dancing")


def test_one_shot_gets_a_cap_and_a_loop_never_has_one() -> None:
    manifest = parse_motion_manifest(
        _data(
            motions={
                "idle": {"file": "a.mp4", "max_ms": 900},
                "success": {"file": "b.mp4"},
                "error": {"file": "b.mp4", "loop": False, "max_ms": 1200},
            }
        ),
        builtin=False,
    )
    assert manifest.motions["idle"].loop is True
    assert manifest.motions["idle"].max_ms is None
    assert manifest.motions["success"].loop is False
    assert manifest.motions["success"].max_ms == DEFAULT_ONE_SHOT_MAX_MS
    assert manifest.motions["error"].max_ms == 1200
    # One file may serve several states; it is stored once.
    assert manifest.files() == (POSTER_NAME, "a.mp4", "b.mp4")


def test_per_clip_framing_overrides_the_pet_framing() -> None:
    manifest = parse_motion_manifest(
        _data(
            focal=[0.5, 0.3],
            zoom=1.5,
            motions={"idle": {"file": "a.mp4"}, "working": {"file": "b.mp4", "zoom": 2}},
        ),
        builtin=False,
    )
    assert manifest.framing == Framing(focal=(0.5, 0.3), zoom=1.5)
    assert manifest.motions["idle"].framing is None
    assert manifest.motions["working"].framing == Framing(focal=(0.5, 0.5), zoom=2.0)


def test_round_trip_through_json() -> None:
    first = parse_motion_manifest(
        _data(frame="rounded", min_motion_px=0, focal=[0.4, 0.2], zoom=2),
        builtin=False,
    )
    again = parse_motion_manifest(json.loads(json.dumps(first.to_json())), builtin=False)
    assert again == first


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"format": "jarvis-pet/1"}, "format"),
        ({"id": "gigi"}, "user pet id"),
        ({"name": "  "}, "needs a name"),
        ({"poster": "../poster.png"}, "'poster'"),
        ({"frame": "hexagon"}, "'frame'"),
        ({"min_motion_px": 9999}, "min_motion_px"),
        ({"focal": [1.5, 0]}, "'focal'"),
        ({"zoom": 9}, "'zoom'"),
        ({"motions": {}}, "'motions'"),
        ({"motions": {"listening": {"file": "a.mp4"}}}, "'idle'"),
        ({"motions": {"idle": {"file": "a.mp4"}, "dancing": {"file": "a.mp4"}}}, "Unknown"),
        ({"motions": {"idle": {"file": "../a.mp4"}}}, "'file'"),
        ({"motions": {"idle": {"file": "a.mov"}}}, "'file'"),
        ({"motions": {"idle": {"file": "https://x/a.mp4"}}}, "'file'"),
        ({"motions": {"idle": {"file": "a.mp4", "loop": "yes"}}}, "'loop'"),
        (
            {"motions": {"idle": {"file": "a.mp4"}, "success": {"file": "a.mp4", "max_ms": 10}}},
            "max_ms",
        ),
    ],
)
def test_broken_manifests_are_refused(overrides: dict, message: str) -> None:
    with pytest.raises(PetManifestError, match=message):
        parse_motion_manifest(_data(**overrides), builtin=False)


def test_a_builtin_pet_cannot_be_a_motion_pet() -> None:
    with pytest.raises(PetManifestError, match="built-in"):
        parse_motion_manifest(_data(), builtin=True)


def test_sniff_recognises_only_the_two_containers() -> None:
    assert sniff_clip(MP4[:16]) == ".mp4"
    assert sniff_clip(WEBM[:16]) == ".webm"
    assert sniff_clip(b"<svg onload=alert(1)>") is None
    assert sniff_clip(b"") is None


# -- store and loader ---------------------------------------------------------


def _mapping(**extra: object) -> str:
    body: dict = {
        "motions": {
            "idle": {"clip": 0, "loop": True},
            "working": {"clip": 1, "zoom": 1.6, "focal": [0.35, 0.3]},
            "success": {"clip": 0, "loop": False, "max_ms": 4000},
        }
    }
    body.update(extra)
    return json.dumps(body)


def test_store_writes_a_listable_private_pet(tmp_path: Path) -> None:
    store = PetStore(tmp_path)
    manifest = store.add_motion(
        poster_bytes=_poster((1200, 900), "JPEG"),
        clips=[MP4, WEBM, MP4],
        motions_json=_mapping(frame="rounded"),
        name="Me",
        description="My face.",
    )
    folder = tmp_path / manifest.id
    # Only the clips a state uses are stored, under names the store picked.
    assert sorted(p.name for p in folder.iterdir()) == [
        "clip-0.mp4",
        "clip-1.webm",
        "pet.json",
        POSTER_NAME,
    ]
    with Image.open(folder / POSTER_NAME) as poster:
        assert poster.format == "PNG"
        assert max(poster.size) <= MAX_POSTER_EDGE
    listed = store.list()
    assert [m.id for m in listed] == [manifest.id]
    again = loader.read_manifest(folder, builtin=False)
    assert again == manifest
    assert again.frame == "rounded"
    assert again.motions["working"].framing == Framing(focal=(0.35, 0.3), zoom=1.6)
    assert loader.media_path(folder, again, "clip-1.webm") == folder / "clip-1.webm"
    assert loader.media_path(folder, again, "pet.json") is None
    with pytest.raises(PetManifestError, match="no sprite sheet"):
        loader.load_pet(folder, builtin=False)


@pytest.mark.parametrize(
    ("clips", "mapping", "message"),
    [
        ([b"GIF89a" + b"\x00" * 32], _mapping(), "MP4 or WebM"),
        ([MP4], _mapping(), "not uploaded"),
        ([MP4, b""], _mapping(), "empty"),
        ([MP4, b"\x00\x00\x00\x18ftyp" + b"\x00" * MAX_CLIP_BYTES], _mapping(), "8 MB"),
        ([MP4, MP4], json.dumps({"motions": {}}), "idle"),
        ([MP4, MP4], json.dumps({"motions": {"listening": {"clip": 0}}}), "'idle'"),
        ([MP4, MP4], "not json", "valid JSON"),
    ],
)
def test_store_refuses_bad_uploads_and_writes_nothing(
    tmp_path: Path, clips: list[bytes], mapping: str, message: str
) -> None:
    store = PetStore(tmp_path)
    with pytest.raises(PetManifestError, match=message):
        store.add_motion(
            poster_bytes=_poster(), clips=clips, motions_json=mapping, name="Me", description=""
        )
    assert not tmp_path.exists() or not any(tmp_path.iterdir())


def test_store_refuses_a_poster_that_is_not_an_image(tmp_path: Path) -> None:
    with pytest.raises(PetManifestError, match="poster"):
        PetStore(tmp_path).add_motion(
            poster_bytes=MP4, clips=[MP4, MP4], motions_json=_mapping(), name="Me", description=""
        )


def test_a_motion_pet_with_a_missing_clip_is_skipped_from_the_list(tmp_path: Path) -> None:
    store = PetStore(tmp_path)
    manifest = store.add_motion(
        poster_bytes=_poster(), clips=[MP4, MP4], motions_json=_mapping(), name="Me", description=""
    )
    (tmp_path / manifest.id / "clip-1.mp4").unlink()
    assert store.list() == []  # broken pets are skipped, never half-drawn


def test_edit_motion_keeps_existing_clips_and_replaces_only_requested_media(tmp_path: Path) -> None:
    store = PetStore(tmp_path)
    original = store.add_motion(
        poster_bytes=_poster(), clips=[MP4, WEBM], motions_json=_mapping(),
        name="Me", description="Original",
    )
    changed = store.update_motion(
        original.id,
        poster_bytes=_poster((200, 120), "JPEG"),
        clips=[MP4],
        motions_json=json.dumps({
            "frame": "square",
            "motions": {
                "idle": {"clip": "clip-0.mp4"},
                "working": {"clip": 0},
            },
        }),
        name="Gabriel", description="Updated",
    )
    folder = tmp_path / original.id
    assert changed.name == "Gabriel" and changed.frame == "square"
    assert changed.motions["idle"].file == "clip-0.mp4"
    assert changed.motions["working"].file.startswith("clip-")
    assert changed.motions["working"].file != "clip-0.mp4"
    assert sorted(path.name for path in folder.iterdir()) == sorted(
        [*changed.files(), "pet.json"]
    )
    assert loader.read_manifest(folder, builtin=False) == changed


def test_edit_motion_rejects_foreign_clip_without_changing_pet(tmp_path: Path) -> None:
    store = PetStore(tmp_path)
    original = store.add_motion(
        poster_bytes=_poster(), clips=[MP4, WEBM], motions_json=_mapping(),
        name="Me", description="Original",
    )
    with pytest.raises(PetManifestError, match="not in this pet"):
        store.update_motion(
            original.id, poster_bytes=None, clips=[],
            motions_json=json.dumps({"motions": {"idle": {"clip": "../other.mp4"}}}),
            name="Wrong", description="",
        )
    assert loader.read_manifest(tmp_path / original.id, builtin=False) == original


def test_clip_labels_survive_create_and_every_later_edit(tmp_path: Path) -> None:
    """The person's file names stay attached to the clips the store renamed."""
    store = PetStore(tmp_path)
    original = store.add_motion(
        poster_bytes=_poster(), clips=[MP4, WEBM],
        motions_json=json.dumps({"motions": {
            "idle": {"clip": 0, "label": "bust blink.mp4"},
            "listening": {"clip": 0},
            "working": {"clip": 1, "label": "typing.webm"},
        }}),
        name="Me", description="",
    )
    assert dict(original.clip_labels) == {
        "clip-0.mp4": "bust blink.mp4", "clip-1.webm": "typing.webm",
    }

    # An edit that adds a clip and sends no label for the kept ones keeps theirs.
    added = store.update_motion(
        original.id, poster_bytes=None, clips=[MP4],
        motions_json=json.dumps({"motions": {
            "idle": {"clip": "clip-0.mp4"},
            "working": {"clip": "clip-1.webm"},
            "talking": {"clip": 0, "label": "talking-loop.mp4"},
        }}),
        name="Me", description="",
    )
    talking = added.motions["talking"].file
    assert talking.startswith("clip-") and talking != "talking-loop.mp4"
    assert added.label_for("clip-0.mp4") == "bust blink.mp4"
    assert added.label_for("clip-1.webm") == "typing.webm"
    assert added.label_for(talking) == "talking-loop.mp4"
    assert loader.read_manifest(tmp_path / original.id, builtin=False) == added

    # Renaming a kept clip changes only its label; unmapping a clip drops its label.
    renamed = store.update_motion(
        original.id, poster_bytes=None, clips=[],
        motions_json=json.dumps({"motions": {
            "idle": {"clip": "clip-0.mp4", "label": "Blink"},
            "talking": {"clip": talking},
        }}),
        name="Me", description="",
    )
    assert dict(renamed.clip_labels) == {"clip-0.mp4": "Blink", talking: "talking-loop.mp4"}


def test_a_pet_without_labels_shows_the_stored_names() -> None:
    manifest = parse_motion_manifest(_data(), builtin=False)
    assert dict(manifest.clip_labels) == {}
    assert manifest.label_for("clip-0.mp4") == "clip-0.mp4"
    assert "clip_labels" not in manifest.to_json()


def test_labels_for_unused_files_are_dropped_and_bad_shapes_refused() -> None:
    manifest = parse_motion_manifest(
        _data(clip_labels={"clip-0.mp4": "Idle", "clip-9.mp4": "gone", "../x": "no"}),
        builtin=False,
    )
    assert dict(manifest.clip_labels) == {"clip-0.mp4": "Idle"}
    with pytest.raises(PetManifestError, match="clip_labels"):
        parse_motion_manifest(_data(clip_labels=["Idle"]), builtin=False)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  my   clip.mp4 ", "my clip.mp4"),
        ("tab\there\nline", "tab here line"),
        ("bell\x07\u200eclip", "bellclip"),
        ("", None),
        ("   ", None),
        (42, None),
        ("x" * (MAX_CLIP_LABEL + 20), "x" * MAX_CLIP_LABEL),
    ],
)
def test_clip_labels_are_cleaned_not_refused(raw: object, expected: str | None) -> None:
    assert clean_clip_label(raw) == expected


# -- gestures and idle variants (assistant-presence FR-08/FR-12/FR-13) --------


def test_gestures_and_idle_variants_round_trip() -> None:
    manifest = parse_motion_manifest(
        _data(
            motions={"idle": {"file": "a.mp4"}},
            gestures={
                "greet": {"file": "g.webm", "max_ms": 1500, "zoom": 1.4},
                # A gesture may borrow a clip a state already uses.
                "nod": {"file": "a.mp4"},
            },
            idle_variants=["v1.mp4", "v2.webm", "v1.mp4"],
        ),
        builtin=False,
    )
    assert manifest.gestures["greet"].file == "g.webm"
    assert manifest.gestures["greet"].max_ms == 1500
    assert manifest.gestures["greet"].framing == Framing(focal=(0.5, 0.5), zoom=1.4)
    # Gestures are always one-shot: no loop, a cap when none is given.
    assert manifest.gestures["nod"].loop is False
    assert manifest.gestures["nod"].max_ms == DEFAULT_ONE_SHOT_MAX_MS
    assert manifest.idle_variants == ("v1.mp4", "v2.webm")  # deduped, order kept
    assert {"g.webm", "v1.mp4", "v2.webm", "a.mp4"} <= set(manifest.files())

    written = manifest.to_json()
    assert set(written["gestures"]) == {"greet", "nod"}
    assert written["idle_variants"] == ["v1.mp4", "v2.webm"]
    assert "loop" not in written["gestures"]["nod"]
    again = parse_motion_manifest(json.loads(json.dumps(written)), builtin=False)
    assert again == manifest


def test_an_old_manifest_loads_without_gestures() -> None:
    manifest = parse_motion_manifest(_data(), builtin=False)
    assert manifest.gestures == {}
    assert manifest.idle_variants == ()
    assert "gestures" not in manifest.to_json()
    assert "idle_variants" not in manifest.to_json()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"gestures": ["greet"]}, "'gestures'"),
        ({"gestures": {"wave": {"file": "a.mp4"}}}, "Unknown gesture"),
        ({"gestures": {"greet": "a.mp4"}}, "must be an object"),
        ({"gestures": {"greet": {"file": "../a.mp4"}}}, "'file'"),
        ({"gestures": {"greet": {"file": "a.mp4", "loop": True}}}, "'loop'"),
        ({"gestures": {"perk": {"file": "a.mp4", "max_ms": 10}}}, "max_ms"),
        ({"idle_variants": "v.mp4"}, "'idle_variants'"),
        ({"idle_variants": ["../v.mp4"]}, "'idle_variants'"),
        ({"idle_variants": ["v.gif"]}, "'idle_variants'"),
    ],
)
def test_gesture_and_variant_manifests_are_refused(overrides: dict, message: str) -> None:
    with pytest.raises(PetManifestError, match=message):
        parse_motion_manifest(_data(**overrides), builtin=False)


def test_labels_cover_gesture_and_variant_clips(tmp_path: Path) -> None:
    store = PetStore(tmp_path)
    manifest = store.add_motion(
        poster_bytes=_poster(), clips=[MP4, WEBM, MP4],
        motions_json=json.dumps({
            "motions": {"idle": {"clip": 0}},
            "gestures": {"celebrate": {"clip": 1, "label": "party.webm"}},
            "idle_variants": [{"clip": 2, "label": "look around.mp4"}],
        }),
        name="Me", description="",
    )
    assert manifest.gestures["celebrate"].file in manifest.files()
    assert manifest.idle_variants[0] in manifest.files()
    # The labels the person gave survive on the gesture and variant clips.
    gesture_file = manifest.gestures["celebrate"].file
    variant_file = manifest.idle_variants[0]
    assert manifest.label_for(gesture_file) == "party.webm"
    assert manifest.label_for(variant_file) == "look around.mp4"
    again = loader.read_manifest(tmp_path / manifest.id, builtin=False)
    assert again == manifest


def test_edit_motion_keeps_gestures_and_variants(tmp_path: Path) -> None:
    store = PetStore(tmp_path)
    original = store.add_motion(
        poster_bytes=_poster(), clips=[MP4, WEBM],
        motions_json=json.dumps({
            "motions": {"idle": {"clip": 0}},
            "gestures": {"nod": {"clip": 1, "label": "yes.webm"}},
            "idle_variants": [{"clip": 1}],
        }),
        name="Me", description="",
    )
    edited = store.update_motion(
        original.id, poster_bytes=None, clips=[],
        motions_json=json.dumps({
            "motions": {"idle": {"clip": "clip-0.mp4"}},
            "gestures": {"nod": {"clip": "clip-1.webm"}},
            "idle_variants": [{"clip": "clip-1.webm"}],
        }),
        name="Me", description="",
    )
    assert edited.gestures["nod"].file == original.gestures["nod"].file
    assert edited.idle_variants == original.idle_variants
    assert edited.label_for(edited.gestures["nod"].file) == "yes.webm"
    # Dropping the gesture in an edit removes it and frees its clip.
    dropped = store.update_motion(
        original.id, poster_bytes=None, clips=[],
        motions_json=json.dumps({"motions": {"idle": {"clip": "clip-0.mp4"}}}),
        name="Me", description="",
    )
    assert dropped.gestures == {}
    assert dropped.idle_variants == ()
