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
        ("/D:/IdeaProjects/project/Clip.mp4", "D:/IdeaProjects/project/Clip.mp4"),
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
    assert prepare_chat_open(str(clip)) == clip.resolve()
    assert prepare_chat_open(clip.as_uri()) == clip.resolve()
    if clip.drive:
        assert prepare_chat_open("/" + clip.as_posix()) == clip.resolve()
    assert prepare_chat_open(str(folder)) == folder.resolve()


def test_prepare_refuses_a_program(tmp_path: Path) -> None:
    program = tmp_path / "run.exe"
    program.write_bytes(b"nope")
    with pytest.raises(ChatOpenRejected) as caught:
        prepare_chat_open(str(program))
    assert caught.value.reason == "refused-program"


def test_prepare_misses_a_path_that_is_not_there(tmp_path: Path) -> None:
    missing = tmp_path / "gone.mp4"
    with pytest.raises(ChatOpenRejected) as caught:
        prepare_chat_open(str(missing))
    assert caught.value.reason == "not-found"


def test_prepare_rejects_a_word_that_is_not_a_file() -> None:
    with pytest.raises(ChatOpenRejected) as caught:
        prepare_chat_open("just a sentence")
    assert caught.value.reason == "not-a-local-path"


def test_a_filename_opens_from_downloads_whatever_the_type(tmp_path: Path, monkeypatch) -> None:
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    notes = downloads / "notes.md"
    notes.write_text("hello", encoding="utf-8")
    picture = downloads / "shot.png"
    picture.write_bytes(b"png")
    monkeypatch.setattr(
        "dodaios.platform.open_path._user_file_roots", lambda: [downloads]
    )
    assert prepare_chat_open("notes.md") == notes.resolve()
    assert prepare_chat_open("shot.png") == picture.resolve()


def test_a_full_path_wins_over_another_file_with_the_same_name(tmp_path: Path, monkeypatch) -> None:
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    other = downloads / "clip.mp4"
    other.write_bytes(b"other")
    exact = tmp_path / "clip.mp4"
    exact.write_bytes(b"exact")
    monkeypatch.setattr(
        "dodaios.platform.open_path._user_file_roots", lambda: [downloads]
    )
    assert prepare_chat_open(str(exact)) == exact.resolve()


def test_a_relative_link_resolves_inside_the_chat_folder(tmp_path: Path) -> None:
    """`out/clip.mp4` and a bare `shot.png` mean the chat's own folder first."""
    folder = tmp_path / "project"
    clip = folder / "out" / "clip.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"video")
    shot = folder / "shot.png"
    shot.write_bytes(b"png")
    assert prepare_chat_open("out/clip.mp4", cwd=str(folder)) == clip.resolve()
    assert prepare_chat_open("shot.png", cwd=str(folder)) == shot.resolve()
    # A folder the answer names opens too.
    assert prepare_chat_open("out", cwd=str(folder)) == clip.parent.resolve()


def test_a_relative_link_falls_back_to_the_user_folders(tmp_path: Path, monkeypatch) -> None:
    """Not in the chat's folder: the Downloads/Desktop/Documents lookup still runs."""
    folder = tmp_path / "project"
    folder.mkdir()
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    notes = downloads / "notes.md"
    notes.write_text("hello", encoding="utf-8")
    monkeypatch.setattr(
        "dodaios.platform.open_path._user_file_roots", lambda: [downloads]
    )
    assert prepare_chat_open("notes.md", cwd=str(folder)) == notes.resolve()


def test_a_relative_link_cannot_climb_out_of_the_chat_folder(tmp_path: Path) -> None:
    folder = tmp_path / "project"
    folder.mkdir()
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"png")
    with pytest.raises(ChatOpenRejected) as caught:
        prepare_chat_open("../secret.png", cwd=str(folder))
    assert caught.value.reason == "not-found"


def test_an_absolute_link_ignores_the_chat_folder(tmp_path: Path) -> None:
    folder = tmp_path / "project"
    folder.mkdir()
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    (folder / "clip.mp4").write_bytes(b"other")
    assert prepare_chat_open(str(clip), cwd=str(folder)) == clip.resolve()
