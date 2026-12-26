"""Every runner shares the same media delivery and workspace boundary."""

from __future__ import annotations

import asyncio
import base64
import json

import pytest

from dodaios.agent_chat import media
from dodaios.agent_chat.runner_cli import _content_text
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore

PNG = b"\x89PNG\r\n\x1a\nexample image bytes"


def event(output, kind="tool_result", **extra):
    field = "text" if kind == "assistant_text" else "output"
    return {"kind": kind, "ts_ms": 1000, "payload": {"turn_id": "turn", field: output, **extra}}


def normalize(tmp_path, output, kind="tool_result", **extra):
    cwd = tmp_path / "work"
    cwd.mkdir(exist_ok=True)
    return media.normalize_media_event(
        event(output, kind, **extra), cwd=cwd, outputs_root=tmp_path / "archive", scope="session"
    )


def test_mixed_images_videos_and_audio_are_all_delivered(tmp_path):
    outputs = [
        {"url": "https://example.test/a.png"},
        {"url": "https://example.test/b.mp4"},
        {"url": "https://example.test/c.wav"},
    ]
    result = normalize(tmp_path, json.dumps({"results": outputs}))
    assert len(result) == 4
    assert "![image]" in result[1]["payload"]["text"]
    assert "[video]" in result[2]["payload"]["text"]
    assert "[audio]" in result[3]["payload"]["text"]
    assert not (tmp_path / "archive").exists()  # No arbitrary server-side URL fetch.


@pytest.mark.parametrize(
    "shape",
    [
        lambda b: {"content": [{"type": "image", "mimeType": "image/png", "data": b}]},
        lambda b: {"data": [{"b64_json": b}]},
        lambda b: {"inlineData": {"mimeType": "image/png", "data": b}},
        lambda b: {"resource": {"mimeType": "image/png", "blob": b}},
        lambda b: {"type": "image_generation_call", "result": b},
    ],
)
def test_binary_receipt_shapes_become_small_durable_links(tmp_path, shape):
    encoded = base64.b64encode(PNG).decode()
    result = normalize(tmp_path, json.dumps(shape(encoded)))
    assert len(result) == 2
    assert encoded not in json.dumps(result)
    files = list((tmp_path / "archive").rglob("*.png"))
    assert len(files) == 1 and files[0].read_bytes() == PNG
    assert "/api/outputs/" in result[1]["payload"]["text"]


@pytest.mark.parametrize(
    "shape",
    [
        {"image_url": {"url": "https://example.test/signed?id=1"}},
        {"video": {"url": "https://example.test/signed?id=1"}},
        {
            "type": "resource_link",
            "mimeType": "video/mp4",
            "uri": "https://example.test/signed?id=1",
        },
        {"image_url": "https://example.test/signed?id=1"},
    ],
)
def test_extensionless_urls_keep_their_media_hint(tmp_path, shape):
    result = normalize(tmp_path, shape)
    assert len(result) == 2
    assert "#jarvis-media=" in result[1]["payload"]["text"]
    assert "?id=1" in result[1]["payload"]["text"]


@pytest.mark.parametrize(
    "name", ["movie.mp4", "photo with spaces.webp", "sound.mp3", "diagram.svg"]
)
def test_local_cli_files_are_retained_after_the_source_is_removed(tmp_path, name):
    cwd = tmp_path / "work"
    cwd.mkdir()
    source = cwd / name
    source.write_bytes(b"tool-created media")
    result = normalize(tmp_path, {"file_path": str(source)})
    source.unlink()
    assert len(result) == 2
    assert [p.read_bytes() for p in (tmp_path / "archive").rglob("media.*")] == [
        b"tool-created media"
    ]
    assert str(cwd) not in result[1]["payload"]["text"]


def test_markdown_local_media_stays_in_place_without_a_duplicate(tmp_path):
    cwd = tmp_path / "work"
    cwd.mkdir()
    (cwd / "plot.png").write_bytes(PNG)
    result = normalize(tmp_path, "Before.\n\n![Plot](plot.png)\n\nAfter.", "assistant_text")
    assert len(result) == 1
    text = result[0]["payload"]["text"]
    assert "![Plot](</api/outputs/" in text
    assert text.startswith("Before.") and text.endswith("After.")


def test_preserves_normal_links_and_does_not_scan_code_examples(tmp_path):
    text = '[Documentation](https://example.test/docs "Title")\n```sh\nread /secret/photo.png\n```'
    result = normalize(tmp_path, text, "assistant_text")
    assert result == [event(text, "assistant_text")]


def test_quoted_cli_media_paths_with_spaces(tmp_path):
    cwd = tmp_path / "work"
    cwd.mkdir()
    (cwd / "final movie.mp4").write_bytes(b"video")
    result = normalize(tmp_path, 'Saved "final movie.mp4"', "assistant_text")
    assert len(result) == 2
    assert "[video]" in result[1]["payload"]["text"]


@pytest.mark.parametrize(
    "name,reference", [("frame#1.png", "frame#1.png"), ("my photo.png", "my%20photo.png")]
)
def test_local_media_filenames_are_not_mistaken_for_url_fragments(tmp_path, name, reference):
    cwd = tmp_path / "work"
    cwd.mkdir()
    (cwd / name).write_bytes(PNG)
    result = normalize(tmp_path, {"path": reference})
    assert len(result) == 2
    assert "![image]" in result[1]["payload"]["text"]


def test_plain_remote_url_is_rendered_in_place_without_duplicate(tmp_path):
    result = normalize(tmp_path, "Watch https://example.test/clip.mp4", "assistant_text")
    assert len(result) == 1


def test_plain_text_missing_local_media_is_not_a_receipt(tmp_path):
    missing = tmp_path / "work" / "app" / "windows" / "runner" / "resources" / "app_icon.ico"
    text = f"Checked {missing} and ./missing.png"
    result = normalize(tmp_path, text, "assistant_text")
    assert result == [event(text, "assistant_text")]


def test_plain_text_existing_local_media_is_delivered(tmp_path):
    source = tmp_path / "work" / "app_icon.ico"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"icon")
    result = normalize(tmp_path, f"Created {source}", "assistant_text")
    assert len(result) == 2
    assert "![image]" in result[1]["payload"]["text"]


def test_mixed_assistant_content_keeps_text_and_each_visual_in_order(tmp_path):
    blocks = [
        {"type": "text", "text": "First image:"},
        {"type": "image_url", "image_url": {"url": "https://example.test/first.png"}},
        {"type": "text", "text": "Then the video:"},
        {"type": "video", "url": "https://example.test/second.mp4"},
    ]
    result = normalize(tmp_path, json.dumps({"content": blocks}), "assistant_text")
    assert len(result) == 1
    text = result[0]["payload"]["text"]
    assert (
        text.index("First image:")
        < text.index("![image]")
        < text.index("Then the video:")
        < text.index("[video]")
    )
    assert "image_url" not in text


def test_uploaded_media_uses_the_existing_attachment_url_contract(tmp_path):
    cwd = tmp_path / "work"
    cwd.mkdir()
    (cwd / "upload.mp4").write_bytes(b"video attachment")
    original = {
        "kind": "user_message",
        "payload": {
            "text": "Watch this",
            "attachments": [{"name": "upload.mp4", "kind": "other", "reference": '"upload.mp4"'}],
        },
    }
    result = media.normalize_media_event(
        original, cwd=cwd, outputs_root=tmp_path / "archive", scope="session"
    )
    assert len(result) == 1
    attachment = result[0]["payload"]["attachments"][0]
    assert attachment["url"].startswith("/api/outputs/")
    assert "reference" not in attachment
    assert result[0]["payload"]["text"] == "Watch this"


def test_backend_and_renderer_recognize_the_same_media_extensions():
    import re
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[3]
        / "dodaios/ui/web/frontend/src/components/agentchat/MediaPreview.tsx"
    ).read_text(encoding="utf-8")
    block = source.split("const EXTENSIONS:", 1)[1].split("};", 1)[0]
    frontend = dict(re.findall(r'(\w+): "(image|video|audio)"', block))
    assert frontend == {ext[1:]: mime.split("/", 1)[0] for ext, mime in media.MEDIA_TYPES.items()}


def test_archived_video_supports_byte_ranges_for_seeking(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from dodaios.ui.web.outputs_routes import router

    cwd = tmp_path / "work"
    cwd.mkdir()
    data = b"video byte range fixture"
    (cwd / "clip.mp4").write_bytes(data)
    result = normalize(tmp_path, {"path": "clip.mp4"})
    url = result[1]["payload"]["text"].split("(<", 1)[1].split(">)", 1)[0]
    app = FastAPI()
    app.state.outputs_root = tmp_path / "archive"
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get(url, headers={"Range": "bytes=0-3"})
        assert response.status_code == 206
        assert response.content == data[:4]
        assert response.headers["content-type"] == "video/mp4"


def test_changing_media_is_not_published_as_a_complete_artifact(tmp_path):
    file = tmp_path / "clip.mp4"
    file.write_bytes(b"initial")
    expected = file.stat()
    file.write_bytes(b"still being written")
    archive = tmp_path / "archive"
    normalizer = media.MediaNormalizer(tmp_path, archive, "session")
    with file.open("rb") as source, pytest.raises(ValueError, match="changed"):
        normalizer._archive(source, ".mp4", expected)
    assert not list(archive.rglob(".standalone-run.json"))


def test_metadata_filenames_do_not_pick_up_unrelated_workspace_images(tmp_path):
    cwd = tmp_path / "work"
    cwd.mkdir()
    (cwd / "logo.png").write_bytes(PNG)
    result = normalize(
        tmp_path, {"filename": "logo.png", "iconLink": "https://example.test/icon.png"}
    )
    assert len(result) == 1
    assert not (tmp_path / "archive").exists()


@pytest.mark.parametrize("key", ["output", "outputs", "artifacts", "files", "media"])
def test_plain_output_lists_still_deliver_each_media_url(tmp_path, key):
    result = normalize(
        tmp_path, {key: ["https://example.test/a.png", "https://example.test/b.mp4"]}
    )
    assert len(result) == 3


def test_media_in_failed_tool_output_is_not_claimed_as_a_result(tmp_path):
    result = normalize(tmp_path, "https://example.test/photo.png", is_error=True)
    assert len(result) == 1


@pytest.mark.parametrize(
    "reference",
    [
        "../secret.png",
        "file:///etc/private.png",
        "https://user:password@example.test/a.png",
        "javascript:alert(1).png",
    ],
)
def test_invalid_or_outside_workspace_media_is_not_imported(tmp_path, reference):
    (tmp_path / "secret.png").write_bytes(PNG)
    result = normalize(tmp_path, {"path": reference})
    assert not list((tmp_path / "archive").glob("*"))
    assert all("![image]" not in str(item) for item in result)
    assert result[-1]["kind"] == "error"


@pytest.mark.parametrize("inside", [False, True])
def test_pictures_handed_to_an_agent_are_neither_shown_nor_reported(tmp_path, inside):
    # The receipt of a work order lists the person's own screenshots, copied
    # for the agent (often outside this chat's workspace). They are input.
    cwd = tmp_path / "work"
    cwd.mkdir()
    copy = (cwd if inside else tmp_path) / "img_handed.png"
    copy.write_bytes(PNG)
    receipt = {
        "status": "created",
        "deliveries": [
            {
                "status": "accepted",
                "images": [{"image_ref": "img_abc", "path": str(copy), "availability": "verified"}],
            }
        ],
    }
    result = normalize(tmp_path, json.dumps(receipt), name="mcp__dodaios__workspace-orchestrate")
    assert [item["kind"] for item in result] == ["tool_result"]
    assert json.loads(result[0]["payload"]["output"]) == receipt
    assert not (tmp_path / "archive").exists()


def test_a_picture_returned_inline_with_a_reference_is_still_shown(tmp_path):
    shot = {
        "image_ref": "img_abc",
        "type": "image",
        "mimeType": "image/png",
        "data": base64.b64encode(PNG).decode(),
    }
    result = normalize(tmp_path, json.dumps(shot), name="make_picture")
    assert [item["kind"] for item in result] == ["tool_result", "assistant_text"]
    assert "![image]" in result[1]["payload"]["text"]


def test_import_limit_reports_an_error_instead_of_silently_hiding_media(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "MAX_FILE_BYTES", 2)
    cwd = tmp_path / "work"
    cwd.mkdir()
    (cwd / "large.mp4").write_bytes(b"large video")
    result = normalize(tmp_path, {"path": "large.mp4"})
    assert result[-1]["kind"] == "error"
    assert not list((tmp_path / "archive").rglob("media.mp4"))


def test_claude_shaped_content_does_not_discard_non_text_media():
    blocks = [
        {"type": "text", "text": "Here is the video"},
        {"type": "resource_link", "mimeType": "video/mp4", "uri": "https://example.test/video.mp4"},
    ]
    assert json.loads(_content_text(blocks)) == blocks


@pytest.mark.parametrize("provider", ["openai", "google", "openai-codex", "arbitrary-cli"])
def test_service_persists_and_streams_media_for_any_provider(tmp_path, monkeypatch, provider):
    monkeypatch.setenv("JARVIS_ISOLATION_ROOT", str(tmp_path / "archive"))
    store = AgentChatStore(tmp_path / "chat.db")
    session = store.create_session(provider=provider, model="", effort="", cwd=str(tmp_path))
    service = AgentChatService(store)
    queue = service.subscribe(session.session_id)
    asyncio.run(
        service._emit(session.session_id, event('{"url":"https://example.test/result.webm"}'))
    )
    persisted = store.list_events(session.session_id)
    assert [item["kind"] for item in persisted] == ["tool_result", "assistant_text"]
    assert queue.get_nowait() == persisted[0]
    assert queue.get_nowait() == persisted[1]
    assert "[video]" in persisted[1]["payload"]["text"]
    store.close()


def test_display_errors_are_marked_so_they_never_fail_the_turn(tmp_path):
    result = normalize(tmp_path, {"path": "../missing.png"})
    assert result[-1]["kind"] == "error"
    assert result[-1]["payload"]["display_only"] is True


def test_media_a_tool_merely_mentions_is_not_posted_to_the_chat(tmp_path):
    # A README read during research: CI badge, docs screenshots, a file list.
    cwd = tmp_path / "work"
    (cwd / "docs").mkdir(parents=True)
    (cwd / "docs" / "shot.png").write_bytes(PNG)
    readme = (
        "[![CI](https://github.com/o/r/actions/workflows/ci.yml/badge.svg)](https://x.test)\n"
        "![Shot](docs/shot.png)\nSee docs/shot.png and https://example.test/hero.png"
    )
    assert normalize(tmp_path, readme) == [event(readme)]
    assert not (tmp_path / "archive").exists()


@pytest.mark.parametrize(
    "name", ["Read", "WebFetch", "WebSearch", "Glob", "read_file", "view_image", "mcp__d__search"]
)
def test_inspection_tools_never_post_media(tmp_path, name):
    encoded = base64.b64encode(PNG).decode()
    output = json.dumps({"content": [{"type": "image", "mimeType": "image/png", "data": encoded}]})
    cwd = tmp_path / "work"
    cwd.mkdir()
    result = media.normalize_media_event(
        event(output), cwd=cwd, outputs_root=tmp_path / "archive", scope="s", tool_name=name
    )
    assert result == [event(output)]


@pytest.mark.parametrize("name", ["Bash", "Write", "generate_image", "mcp__x__create_video"])
def test_producing_tools_still_post_their_media(tmp_path, name):
    cwd = tmp_path / "work"
    cwd.mkdir()
    (cwd / "out.png").write_bytes(PNG)
    result = media.normalize_media_event(
        event({"path": "out.png"}),
        cwd=cwd,
        outputs_root=tmp_path / "archive",
        scope="s",
        tool_name=name,
    )
    assert len(result) == 2 and "![image]" in result[1]["payload"]["text"]


@pytest.mark.parametrize(
    "name",
    [
        "mcp__claude-in-chrome__computer",
        "mcp__Claude_Preview__preview_screenshot",
        "mcp__playwright__browser_take_screenshot",
        "mcp__computer-use__screenshot",
    ],
)
def test_capture_tools_post_the_screenshot_they_returned(tmp_path, name):
    """What the agent just captured shows in its thread, like a desktop app's trace."""
    encoded = base64.b64encode(PNG).decode()
    blocks = [
        {"type": "text", "text": "Took a screenshot of https://example.test/badge.svg"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": encoded}},
    ]
    cwd = tmp_path / "work"
    cwd.mkdir()
    result = media.normalize_media_event(
        event(json.dumps(blocks)),
        cwd=cwd,
        outputs_root=tmp_path / "archive",
        scope="s",
        tool_name=name,
    )
    pictures = [item for item in result if item["kind"] == "assistant_text"]
    assert len(pictures) == 1 and "![image]" in pictures[0]["payload"]["text"]
    # Only the picture it returned: the URL it mentions is never fetched or shown.
    assert "badge.svg" not in pictures[0]["payload"]["text"]


def test_a_capture_tool_naming_a_file_posts_nothing(tmp_path):
    cwd = tmp_path / "work"
    cwd.mkdir()
    (cwd / "old.png").write_bytes(PNG)
    output = {"path": "old.png", "url": "https://example.test/hero.png"}
    result = media.normalize_media_event(
        event(output),
        cwd=cwd,
        outputs_root=tmp_path / "archive",
        scope="s",
        tool_name="browser_snapshot",
    )
    assert [item["kind"] for item in result] == ["tool_result"]


# ------------------------------------------------------------------ pages and temp folders

PAGE = b"<!doctype html><html><body><h1>Report</h1></body></html>"


def test_a_page_linked_with_image_syntax_is_archived_and_shown_in_place(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "report.html").write_bytes(PAGE)
    result = normalize(tmp_path, "Here it is:\n\n![Weekly report](report.html)", "assistant_text")
    assert len(result) == 1
    text = result[0]["payload"]["text"]
    assert "![Weekly report](</api/outputs/chat-media-" in text
    assert "/media.html/download?disposition=inline>)" in text
    stored = list((tmp_path / "archive").glob("chat-media-*/tasks/chat/artifacts/files/media.html"))
    assert [file.read_bytes() for file in stored] == [PAGE]
    # The copy holds when the agent's file is gone.
    (work / "report.html").unlink()
    assert stored[0].read_bytes() == PAGE


@pytest.mark.parametrize(
    "text",
    [
        "I updated `index.html` and index.html for you.",
        "See [the page](index.html).",
        "Docs: ![remote](https://example.test/index.html) and https://example.test/index.html",
        '{"path": "index.html"}',
    ],
)
def test_a_page_is_only_shown_when_the_answer_shows_it(tmp_path, text):
    # A web project's own pages are named all the time; none of that is "show this".
    work = tmp_path / "work"
    work.mkdir()
    (work / "index.html").write_bytes(PAGE)
    result = normalize(tmp_path, text, "assistant_text")
    assert [item["kind"] for item in result] == ["assistant_text"]
    assert result[0]["payload"]["text"] == text
    assert not list((tmp_path / "archive").glob("*"))


def test_a_tool_result_never_shows_a_page(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "index.html").write_bytes(PAGE)
    result = normalize(tmp_path, {"path": "index.html", "output": "![x](index.html)"}, name="Write")
    assert [item["kind"] for item in result] == ["tool_result"]
    assert not list((tmp_path / "archive").glob("*"))


def test_a_page_too_large_for_a_figure_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "MAX_PAGE_BYTES", 10)
    work = tmp_path / "work"
    work.mkdir()
    (work / "big.html").write_bytes(PAGE)
    result = normalize(tmp_path, "![Big](big.html)", "assistant_text")
    assert result[0]["payload"]["text"] == "![Big](big.html)"
    assert result[-1]["kind"] == "error"
    assert "too large" in result[-1]["payload"]["message"]


def _normalize_thread(tmp_path, scratch, text):
    cwd = tmp_path / "work"
    cwd.mkdir(exist_ok=True)
    return media.normalize_media_event(
        event(text, "assistant_text"),
        cwd=cwd,
        outputs_root=tmp_path / "archive",
        scope="session",
        extra_roots=(scratch,),
    )


def test_a_coding_thread_shows_what_its_agent_saved_in_a_temp_folder(tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "chart.png").write_bytes(PNG)
    (scratch / "flow.html").write_bytes(PAGE)
    text = f"![Chart]({scratch / 'chart.png'})\n\n![Flow]({scratch / 'flow.html'})"
    result = _normalize_thread(tmp_path, scratch, text)
    assert [item["kind"] for item in result] == ["assistant_text"]
    shown = result[0]["payload"]["text"]
    assert "![Chart](</api/outputs/chat-media-" in shown and "media.png" in shown
    assert "![Flow](</api/outputs/chat-media-" in shown and "media.html" in shown
    assert str(scratch) not in shown


def test_a_temp_folder_does_not_widen_what_prose_reaches(tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "chart.png").write_bytes(PNG)
    (tmp_path / "private.png").write_bytes(PNG)
    # A file merely named is looked for in the workspace only.
    named = _normalize_thread(tmp_path, scratch, f"Saved it as {scratch / 'chart.png'} for you.")
    assert [item["kind"] for item in named] == ["assistant_text"]
    # A file outside every allowed folder is refused.
    _assert_refused(tmp_path, scratch, tmp_path / "private.png")


def test_a_link_out_of_a_temp_folder_is_refused(tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (tmp_path / "private.png").write_bytes(PNG)
    link = scratch / "way-out.png"
    try:
        link.symlink_to(tmp_path / "private.png")
    except OSError:
        pytest.skip("this account may not create symlinks")
    _assert_refused(tmp_path, scratch, link)


def _assert_refused(tmp_path, scratch, reference):
    refused = _normalize_thread(tmp_path, scratch, f"![x]({reference})")
    assert refused[0]["payload"]["text"] == f"![x]({reference})"
    assert refused[-1]["kind"] == "error"
    assert not list((tmp_path / "archive").glob("*"))


def test_temp_roots_are_real_folders_named_once():
    import tempfile
    from pathlib import Path

    roots = media.temp_roots()
    assert Path(tempfile.gettempdir()).resolve() in roots
    assert len(set(roots)) == len(roots)
    assert all(root.is_dir() and root == root.resolve() for root in roots)


@pytest.mark.parametrize(
    ("surface", "shown"),
    [("agent", True), ("jarvis", False)],
)
def test_only_a_coding_thread_reaches_the_temp_folder(tmp_path, monkeypatch, surface, shown):
    monkeypatch.setenv("JARVIS_ISOLATION_ROOT", str(tmp_path / "archive"))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "chart.png").write_bytes(PNG)
    monkeypatch.setattr(media, "temp_roots", lambda: (scratch,))
    work = tmp_path / "work"
    work.mkdir()
    store = AgentChatStore(tmp_path / "chat.db")
    session = store.create_session(
        provider="openai-codex", model="", effort="", cwd=str(work), surface=surface
    )
    service = AgentChatService(store)
    asyncio.run(
        service._emit(
            session.session_id, event(f"![Chart]({scratch / 'chart.png'})", "assistant_text")
        )
    )
    persisted = store.list_events(session.session_id)
    assert ("/api/outputs/chat-media-" in persisted[0]["payload"]["text"]) is shown
    store.close()


def test_the_renderer_draws_only_the_pages_this_module_stores():
    from pathlib import Path

    frontend = Path(__file__).resolve().parents[3] / "dodaios/ui/web/frontend/src/components"
    preview = (frontend / "agentchat/MediaPreview.tsx").read_text(encoding="utf-8")
    assert 'const CHAT_MEDIA_PREFIX = "/api/outputs/chat-media-";' in preview
    page = (frontend / "outputs/PagePreview.tsx").read_text(encoding="utf-8")
    assert f"MAX_PAGE_CHARS = {media.MAX_PAGE_BYTES:_}" in page


def test_plain_markdown_image_links_stay_inline_file_links(tmp_path):
    cwd = tmp_path / "work"
    cwd.mkdir()
    logo = cwd / "dodaios-logo.png"
    vector = cwd / "dodaios-logo.svg"
    icon = cwd / "dodaios.ico"
    logo.write_bytes(PNG)
    vector.write_bytes(b"<svg/>")
    icon.write_bytes(b"ico")
    text = (
        f"Copied from [dodaios-logo.png](file:///{logo.as_posix()}) and "
        f"vector ([dodaios-logo.svg](<file:///{vector.as_posix()}>)) plus "
        f"Windows icon ([dodaios.ico](dodaios.ico))."
    )
    result = normalize(tmp_path, text, "assistant_text", prose_images=False)
    assert [item["kind"] for item in result] == ["assistant_text"]
    assert result[0]["payload"]["text"] == text
    assert not (tmp_path / "archive").exists()


def test_coding_thread_ignores_prose_image_mentions_but_keeps_explicit_images_and_videos(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("JARVIS_ISOLATION_ROOT", str(tmp_path / "archive"))
    work = tmp_path / "work"
    work.mkdir()
    (work / "dodaios-logo.png").write_bytes(PNG)
    (work / "dodaios.ico").write_bytes(b"ico")
    (work / "chart.png").write_bytes(PNG)
    (work / "demo.mp4").write_bytes(b"video")

    store = AgentChatStore(tmp_path / "chat.db")
    session = store.create_session(
        provider="openai-codex", model="", effort="", cwd=str(work), surface="agent"
    )
    service = AgentChatService(store)

    # Mentioning workspace image files in backticks, links, or prose never spawns media blocks.
    mention = "Updated `dodaios-logo.png`, [dodaios-logo.png](dodaios-logo.png), and dodaios.ico."
    asyncio.run(service._emit(session.session_id, event(mention, "assistant_text")))
    persisted = store.list_events(session.session_id)
    assert len(persisted) == 1
    assert persisted[0]["payload"]["text"] == mention

    # Explicit image syntax and video links still archive and render.
    explicit = "Here is the chart:\n\n![Chart](chart.png)\n\nAnd [Demo](demo.mp4)"
    asyncio.run(service._emit(session.session_id, event(explicit, "assistant_text")))
    persisted = store.list_events(session.session_id)
    assert len(persisted) == 2
    assert "![Chart](</api/outputs/chat-media-" in persisted[1]["payload"]["text"]
    assert "[Demo](</api/outputs/chat-media-" in persisted[1]["payload"]["text"]
    store.close()


def test_message_queued_notice_normalizes_attachment_urls(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ISOLATION_ROOT", str(tmp_path / "archive"))
    work = tmp_path / "work"
    drops = work / ".jarvis" / "drops"
    drops.mkdir(parents=True)
    (drops / "shot.png").write_bytes(PNG)

    store = AgentChatStore(tmp_path / "chat.db")
    session = store.create_session(
        provider="openai-codex", model="", effort="", cwd=str(work), surface="agent"
    )
    service = AgentChatService(store)

    asyncio.run(
        service._emit(
            session.session_id,
            {
                "kind": "notice",
                "payload": {
                    "kind": "message_queued",
                    "queue_id": "q-1",
                    "text": "look at this",
                    "typed": "look at this",
                    "attachments": [
                        {
                            "name": "shot.png",
                            "reference": "@.jarvis/drops/shot.png",
                            "kind": "image",
                            "described_by": "vision",
                            "note": "",
                        }
                    ],
                },
            },
        )
    )
    persisted = store.list_events(session.session_id)
    assert len(persisted) == 1
    attachments = persisted[0]["payload"]["attachments"]
    assert len(attachments) == 1
    assert "reference" not in attachments[0]
    assert attachments[0]["name"] == "shot.png"
    assert attachments[0]["url"].startswith("/api/outputs/chat-media-")
    store.close()
