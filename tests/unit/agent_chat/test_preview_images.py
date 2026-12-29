"""Project-scoped review screenshots in new and historical coding answers."""

import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from dodaios.agent_chat.media import normalize_media_event
from dodaios.core import paths, preview_screens
from dodaios.ui.web.agent_chat_routes.files import _restore_preview_frame


@pytest.fixture
def shot(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path.resolve())
    root = preview_screens.preview_cache_root(tmp_path / "repo")
    folder = preview_screens.folder(root, "12-" + "a" * 40)
    folder.mkdir(parents=True)
    buf = io.BytesIO()
    Image.new("RGB", (12, 10)).save(buf, "PNG")
    file = folder / (preview_screens.check_png(buf.getvalue()) + ".png")
    file.write_bytes(buf.getvalue())
    return file


def answer(text):
    return {"kind": "assistant_text", "payload": {"text": text}}


def test_live_and_historical_answers_share_the_same_archive(tmp_path, monkeypatch, shot):
    output = tmp_path / "outputs"
    monkeypatch.setattr(paths, "resolve_outputs_root", lambda _: output)
    session = SimpleNamespace(cwd=str(tmp_path / "repo"), session_id="chat")
    event = answer(f"![Before]({shot})\n\n![After](<{shot}>)")
    args = dict(cwd=Path(session.cwd), outputs_root=output, scope="chat", prose_images=False)
    assert "outside" in normalize_media_event(event, **args)[-1]["payload"]["message"]
    live = normalize_media_event(event, preview_images=True, **args)
    assert len(live) == 1
    assert live[0]["payload"]["text"].count("/api/outputs/chat-media-") == 2
    frame = json.dumps({"type": "history", "events": [event]})
    assert json.loads(_restore_preview_frame(session, frame))["events"] == live
    assert str(shot) in event["payload"]["text"]
    assert next(output.rglob("media.png")).read_bytes() == shot.read_bytes()


@pytest.mark.parametrize("case", ["other", "digest", "symlink", "code", "plain", "key"])
def test_review_cache_is_not_a_general_media_root(tmp_path, shot, case):
    cwd = tmp_path / ("other" if case == "other" else "repo")
    if case == "digest":
        shot.write_bytes(b"changed")
    if case == "symlink":
        target = shot.rename(tmp_path / "elsewhere.png")
        try:
            shot.symlink_to(target)
        except OSError:
            pytest.skip("Creating symlinks requires privileges on this host")
    if case == "key":
        shot = shot.parent.rename(shot.parent.with_name("invalid")) / shot.name
    text = f"![Test]({shot})"
    if case == "code":
        text = f"```\n{text}\n```"
    if case == "plain":
        text = text[1:]
    result = normalize_media_event(
        answer(text),
        cwd=cwd,
        outputs_root=tmp_path / "out",
        scope="chat",
        prose_images=False,
        preview_images=True,
    )
    assert result[0]["payload"]["text"] == text
    assert not (tmp_path / "out").exists()
