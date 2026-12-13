"""Chat links to a file or folder must resolve to that path, and nothing else."""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.platform.open_path import ChatOpenRejected, chat_link_path, prepare_chat_open


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (r"C:\Users\me\Clip.mp4", r"C:\Users\me\Clip.mp4"),
        ("C:/Users/me/Clip.mp4", "C:/Users/me/Clip.mp4"),
        ("file:///C:/Users/me/My%20Clip.mp4", "C:/Users/me/My Clip.mp4"),
        ("file://C:/Users/me/Clip.mp4", "C:/Users/me/Clip.mp4"),
        ("file://localhost/C:/Users/me/Clip.mp4", "C:/Users/me/Clip.mp4"),
        ("file:///home/me/clip.mp4", "/home/me/clip.mp4"),
        ("<C:/Users/me/Clip.mp4>", "C:/Users/me/Clip.mp4"),
        ("~/Downloads/clip.mp4", "~/Downloads/clip.mp4"),
        ("/home/me/Videos/clip.mp4", "/home/me/Videos/clip.mp4"),
    ],
)
def test_local_paths_are_recognized(raw: str, expected: str) -> None:
    assert chat_link_path(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "clip.mp4",
        "./clip.mp4",
        r"\\server\share\clip.mp4",
        "file://server/share/clip.mp4",
        "https://example.test/clip.mp4",
        "javascript:alert(1)",
        "/api/outputs/run/files/clip.mp4/download",
        "",
    ],
)
def test_web_relative_and_network_paths_are_not_local_opens(raw: str) -> None:
    assert chat_link_path(raw) is None


def test_prepare_opens_an_existing_file_or_folder(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    folder = tmp_path / "exports"
    folder.mkdir()
    assert prepare_chat_open(str(clip), roots=(tmp_path,)) == clip.resolve()
    assert prepare_chat_open(clip.as_uri(), roots=(tmp_path,)) == clip.resolve()
    assert prepare_chat_open(str(folder), roots=(tmp_path,)) == folder.resolve()


def test_prepare_refuses_a_program(tmp_path: Path) -> None:
    program = tmp_path / "run.exe"
    program.write_bytes(b"nope")
    with pytest.raises(ChatOpenRejected) as caught:
        prepare_chat_open(str(program), roots=(tmp_path,))
    assert caught.value.reason == "refused-program"


def test_prepare_misses_a_path_that_is_not_there(tmp_path: Path) -> None:
    missing = tmp_path / "gone.mp4"
    with pytest.raises(ChatOpenRejected) as caught:
        prepare_chat_open(str(missing), roots=(tmp_path,))
    assert caught.value.reason == "not-found"


def test_prepare_rejects_a_word_that_is_not_a_file() -> None:
    with pytest.raises(ChatOpenRejected) as caught:
        prepare_chat_open("just a sentence")
    assert caught.value.reason == "not-a-local-path"


def test_only_granted_roots_participate_in_name_lookups(tmp_path: Path) -> None:
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    notes = downloads / "notes.md"
    notes.write_text("hello", encoding="utf-8")
    picture = downloads / "shot.png"
    picture.write_bytes(b"png")
    with pytest.raises(ChatOpenRejected):
        prepare_chat_open("notes.md")
    assert prepare_chat_open("notes.md", roots=(downloads,)) == notes.resolve()
    assert prepare_chat_open("shot.png", roots=(downloads,)) == picture.resolve()


def test_a_full_path_never_falls_back_to_another_file_with_the_same_name(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "clip.mp4").write_bytes(b"other")
    exact = tmp_path / "clip.mp4"
    exact.write_bytes(b"exact")
    with pytest.raises(ChatOpenRejected):
        prepare_chat_open(str(exact), roots=(shared,))
    assert prepare_chat_open(str(exact), roots=(tmp_path,)) == exact.resolve()
    with pytest.raises(ChatOpenRejected):
        prepare_chat_open("clip.mp4", roots=(tmp_path, shared))
