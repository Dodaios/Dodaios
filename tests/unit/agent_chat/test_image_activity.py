"""Image previews use the shared stream, without making private inputs answers."""

import asyncio
import base64
import json
from types import SimpleNamespace

import pytest

from dodaios.agent_chat.events import is_transient, make_event
from dodaios.agent_chat.image_activity import ImageActivity, operation, preview_event
from dodaios.agent_chat.runner_cli.codex import _CodexState, translate_codex_line
from dodaios.agent_chat.runner_cli.codex_cloud_ws import _CodexCloudWsClient
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_runtimes.acp import AcpTurn

PNG = b"\x89PNG\r\n\x1a\n" + bytes(18_000)
ENCODED = base64.b64encode(PNG).decode()
IMAGE = {"type": "image", "mimeType": "image/png", "data": ENCODED}


def packet(kind, **fields):
    return make_event(kind, {"turn_id": "t", "call_id": "c", **fields})


@pytest.fixture
def stream(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ISOLATION_ROOT", str(tmp_path / "archive"))
    store = AgentChatStore(tmp_path / "chat.db")
    service = AgentChatService(store)
    session = store.create_session(provider="local", model="", effort="", cwd=str(tmp_path))
    sid = session.session_id
    queue = service.subscribe(sid)

    async def emit(event):
        await service._emit(sid, event)

    yield SimpleNamespace(emit=emit, queue=queue, history=lambda: store.list_events(sid))
    store.close()


@pytest.mark.parametrize("runner", sorted(CLI_RUNNERS))
def test_exact_upload_at_start_and_no_path_import(stream, tmp_path, runner):
    (tmp_path / "input.png").write_bytes(PNG)
    (tmp_path / "other.png").write_bytes(PNG)
    upload = {"kind": "image", "reference": "@input.png", "name": "input.png"}

    async def run():
        await stream.emit(packet("user_message", attachments=[upload]))
        for path in ["other.png", "../input.png", str(tmp_path / "input.png")]:
            await stream.emit(packet("tool_call", runner=runner, name="Read", input={"path": path}))
            await stream.emit(packet("tool_result", output="done"))

    asyncio.run(run())
    events = stream.history()
    assert "image_urls" not in events[1]["payload"]
    assert "image_urls" not in events[3]["payload"]
    assert events[5]["payload"]["image_urls"] == [events[0]["payload"]["attachments"][0]["url"]]
    assert len(events) == 7


def test_inspection_is_scoped_and_binary_stays_out_of_the_log(stream):
    async def run():
        await stream.emit(packet("tool_call", name="mcp__photos__view_image", input={}))
        await stream.emit(
            packet(
                "tool_result",
                output=json.dumps(
                    {
                        "content": [
                            IMAGE,
                            IMAGE,
                            {"path": "foreign.png", "url": "https://example.test/a.png"},
                        ]
                    }
                ),
            )
        )

    asyncio.run(run())
    start, result = stream.history()
    assert start["payload"]["image_mode"] == "inspect"
    urls = result["payload"]["image_urls"]
    assert len(urls) == 1 and urls[0].startswith("/api/outputs/chat-media-")
    assert ENCODED not in str(result)


def test_partial_is_live_only_and_late_or_cross_session_frames_are_ignored(stream):
    frame = preview_event("t", "c", IMAGE)
    assert frame and is_transient(frame)
    tracker = ImageActivity()
    tracker.apply("one", packet("tool_call", name="generate_image"))
    assert tracker.apply("two", frame) is None
    assert tracker.apply("one", packet("image_preview", agent_id="other")) is None

    async def run():
        await stream.emit(packet("tool_call", name="generate_image"))
        await stream.emit(frame)
        await stream.emit(packet("tool_result", output="", is_error=True))
        await stream.emit(frame)

    asyncio.run(run())
    assert len(stream.history()) == 2
    assert stream.queue.qsize() == 3
    stream.queue.get_nowait()
    assert stream.queue.get_nowait()["payload"]["frame"].endswith(ENCODED)
    assert not preview_event("t", "c", {"data": "https://example.test/a.png"})
    assert not preview_event("t", "c", {"data": ENCODED * 200})


def test_acp_updates_keep_the_full_result_and_only_one_final_receipt(stream):
    turn = AcpTurn("t", ".", "")

    async def update(kind, **fields):
        await turn._on_update(
            {"update": {"toolCallId": "c", "sessionUpdate": kind, **fields}}, stream
        )

    async def run():
        await update("tool_call", title="generate_image")
        content = [{"type": "content", "content": IMAGE}]
        for status in ("in_progress", "completed", "completed"):
            await update("tool_call_update", status=status, content=content)

    asyncio.run(run())
    start, result, answer = stream.history()
    assert start["payload"]["image_mode"] == "generate"
    assert result["payload"]["image_urls"][0] in answer["payload"]["text"]
    assert ENCODED not in str(result)
    assert stream.queue.qsize() == 4


def test_native_items_do_not_expose_raw_results_or_file_identifiers(stream):
    async def run():
        ws = _CodexCloudWsClient(
            None,
            SimpleNamespace(emit=stream.emit, turn_id="t", session=SimpleNamespace(model="")),
            new_thread=True,
        )
        await ws._handle_item_completed({"id": "a", "type": "imageView", "path": "unknown.png"})
        await ws._handle_item_completed({"id": "b", "type": "imageGeneration", "result": ENCODED})

    asyncio.run(run())
    events = stream.history()
    assert [e["payload"]["image_mode"] for e in events[:4]] == ["inspect"] * 2 + ["generate"] * 2
    assert ENCODED not in str(events)
    assert len(events) == 5
    state = _CodexState("t")
    item = {"type": "image_generation", "id": "i", "fileId": "private"}
    start, finish = translate_codex_line({"type": "item.completed", "item": item}, state)
    assert start["payload"]["name"] == "generate_image"
    assert "private" not in str(finish)


def test_clear_forgets_authorization_and_unrelated_reads_are_not_image_tools():
    tracker = ImageActivity()
    tracker.remember(
        "s",
        ".",
        {"attachments": [{"reference": "a.png", "kind": "image"}]},
        {"attachments": [{"url": "/api/outputs/chat-media-test"}]},
    )
    tracker.apply("s", make_event("conversation_cleared"))
    call = packet("tool_call", name="view_image", input={"path": "a.png"}, image_urls=["fake"])
    assert "image_urls" not in tracker.apply("s", call)["payload"]
    assert not operation("Read", {"path": "report.md"})
    assert not operation("search_images")
    assert not operation("RunCommand", {"command": "view_image a.png"})


def test_native_frame_and_final_do_not_duplicate_file_recovery(tmp_path):
    from dodaios.agent_chat.generated_images import collect_generated_images

    state = _CodexState("t")
    item = {"type": "image_generation", "id": "i"}
    (start,) = translate_codex_line({"type": "item.started", "item": item}, state)
    (partial,) = translate_codex_line(
        {"type": "item.updated", "item": {**item, "partial_image_b64": ENCODED}}, state
    )
    (final,) = translate_codex_line(
        {"type": "item.completed", "item": {**item, "result": ENCODED}}, state
    )
    assert (
        start["payload"]["call_id"] == partial["payload"]["call_id"] == final["payload"]["call_id"]
    )
    assert is_transient(partial)
    thread = "0ea9e69b-52c0-4c0f-a0de-46cd4d60ce93"
    folder = tmp_path / "generated_images" / thread
    folder.mkdir(parents=True)
    (folder / "a.png").write_bytes(PNG)
    (folder / "b.png").write_bytes(PNG + b"extra")
    found = collect_generated_images(
        codex_home=tmp_path,
        thread_id=thread,
        since=0,
        outputs_root=tmp_path / "out",
        delivered_images=state.delivered_images,
    )
    assert len(found) == 1
    assert found[0].path.read_bytes() == PNG + b"extra"
