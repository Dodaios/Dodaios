"""``/api/agent-chat/factory``: each coding thread's current order, and its files.

The logs come from ``tests/fakes/factory_orders.py``, stored in a real
``AgentChatStore`` and read through the real routes. What only the running
service knows (a turn runs, a card waits) is set on the service.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.events import make_event, now_ms
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web import agent_chat_routes
from dodaios.ui.web.agent_chat_routes import factory, router
from dodaios.ui.web.artifact_view import (
    ARTIFACT_PAGE_CSP,
    PAGE_LINKS_SCRIPT,
    VIEW_HEADER_CSP,
)
from tests.fakes.factory_orders import (
    OrderLog,
    artifact_run,
    normal_run,
    question_run,
    reconnect_log,
    replay,
    retry_run,
)

ORDERS = "/api/agent-chat/factory/orders"

ORDER_KEYS = {
    "session_id", "code", "title", "provider", "agent", "agent_label", "model", "folder",
    "started_by", "running", "updated_ms", "order", "state", "waiting_on", "question",
    "revisions", "files", "revision", "lineage", "changed", "check", "checks", "artifacts",
    "finished", "seq",
}  # fmt: skip


class Factory:
    """One app with a store, its service and a client, as a test drives it."""

    def __init__(self, tmp_path: Path) -> None:
        self.store = AgentChatStore(":memory:")
        self.service = AgentChatService(self.store)
        self.folder = tmp_path / "project"
        self.folder.mkdir()
        app = FastAPI()
        app.include_router(router)
        app.state.agent_chat = self.service
        self.client = TestClient(app)

    def thread(self, events: list[dict[str, Any]] | None = None, **fields: Any) -> str:
        fields.setdefault("provider", "claude")
        fields.setdefault("cwd", str(self.folder))
        session = self.store.create_session(model="m", effort="", **fields)
        if events:
            replay(self.store, session.session_id, events)
        return session.session_id

    def orders(self, **params: Any) -> list[dict[str, Any]]:
        response = self.client.get(ORDERS, params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"generated_ms", "orders"} and body["generated_ms"] > 0
        return body["orders"]

    def order(self, session_id: str) -> dict[str, Any]:
        return next(row for row in self.orders(limit=24) if row["session_id"] == session_id)


@pytest.fixture()
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Factory]:
    # Every test starts with no tracker kept from another one.
    monkeypatch.setattr(factory, "_TRACKERS", factory._Trackers())  # noqa: SLF001
    made = Factory(tmp_path)
    with made.client:
        yield made


def _until(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    """The log up to and with its first event of ``kind``."""
    at = next(i for i, event in enumerate(events) if event["kind"] == kind)
    return events[: at + 1]


# ------------------------------------------------------------- list and shape


def test_an_order_row_has_the_thread_and_its_order(app: Factory) -> None:
    events = normal_run()
    sid = app.thread(events, provider="openai-codex", title="Uploader")
    (row,) = app.orders()

    assert set(row) == ORDER_KEYS
    assert (row["session_id"], row["code"], row["title"]) == (sid, sid[:6], "Uploader")
    assert (row["provider"], row["agent"], row["model"]) == ("openai-codex", "codex", "m")
    assert row["agent_label"]
    assert (row["folder"], row["started_by"], row["running"]) == ("project", "", False)
    assert row["updated_ms"] == events[-1]["ts_ms"]
    assert row["order"] == {
        "turn_id": "turn-1",
        "number": 1,
        "text": "Add a retry to the uploader",
        "started_ms": events[1]["ts_ms"],
    }
    assert row["state"] == "delivered"
    assert (row["revisions"], row["files"], row["checks"]) == (3, 2, 1)
    assert set(row["revision"]) == {
        "id", "number", "call_id", "tool", "input", "path", "named_only", "at_ms", "by_subagent",
    }  # fmt: skip
    assert [r["path"] for r in row["changed"]] == ["tests/test_uploader.py", "src/uploader.py"]
    assert [entry["number"] for entry in row["lineage"]] == [1, 2, 3]
    assert set(row["check"]) == {
        "id", "command", "kind", "passed", "summary", "at_ms", "revision", "current",
    }  # fmt: skip
    assert (row["check"]["passed"], row["check"]["summary"]) == (True, "3 passed")
    assert row["finished"] == {"status": "done", "at_ms": events[-1]["ts_ms"], "error": ""}
    assert (row["question"], row["waiting_on"], row["artifacts"]) == (None, [], [])
    assert row["seq"] == events[-1]["seq"]
    assert "mentions" not in row


def test_the_newest_threads_come_first_and_only_coding_threads_are_listed(app: Factory) -> None:
    older = app.thread(normal_run(1_000_000))
    newer = app.thread(retry_run(2_000_000))
    app.thread(normal_run(3_000_000), surface="jarvis")

    assert [row["session_id"] for row in app.orders()] == [newer, older]
    assert [row["session_id"] for row in app.orders(limit=1)] == [newer]
    assert app.client.get(ORDERS, params={"limit": 0}).status_code == 422
    assert app.client.get(ORDERS, params={"limit": 25}).status_code == 422


def test_a_member_of_a_team_thread_is_left_out(app: Factory, monkeypatch: Any) -> None:
    own = app.thread(normal_run(1_000_000))
    member = app.thread(normal_run(2_000_000))
    monkeypatch.setattr(agent_chat_routes, "_team_sessions", lambda request: {member: "team-1"})
    # The member is the newest thread; the limit still fills with real threads.
    assert [row["session_id"] for row in app.orders(limit=1)] == [own]


def test_the_title_is_the_clis_own_name_for_the_conversation_when_it_gave_one(
    app: Factory, monkeypatch: Any
) -> None:
    app.thread(normal_run(), title="First words")
    assert app.orders()[0]["title"] == "First words"
    monkeypatch.setattr(agent_chat_routes, "_cli_title", lambda svc, session: "Uploader retry")
    assert app.orders()[0]["title"] == "Uploader retry"


# ---------------------------------------------------------------- state rule


def test_a_thread_without_a_turn_is_idle(app: Factory) -> None:
    log = OrderLog()
    log.say("not started yet")
    app.thread()
    app.thread(log.events)
    rows = app.orders()
    assert [(row["state"], row["order"]) for row in rows] == [("idle", None), ("idle", None)]


@pytest.mark.parametrize(
    ("status", "state"), [("done", "delivered"), ("error", "failed"), ("cancelled", "stopped")]
)
def test_a_finished_turn_is_named_by_how_it_ended(app: Factory, status: str, state: str) -> None:
    log = OrderLog()
    log.say("Do it")
    log.start_turn("turn-1")
    log.finish(status, "it broke" if status == "error" else "")
    row = app.order(app.thread(log.events))
    assert row["state"] == state
    assert row["finished"]["status"] == status
    assert row["finished"]["error"] == ("it broke" if status == "error" else "")


def test_an_open_turn_is_working_while_it_runs_and_stopped_when_nothing_runs_it(
    app: Factory, monkeypatch: Any
) -> None:
    sid = app.thread(_until(normal_run(), "tool_result"))
    # No end in the log and no turn in the service: the turn was cut off.
    stopped = app.order(sid)
    assert (stopped["state"], stopped["running"], stopped["finished"]) == ("stopped", False, None)

    monkeypatch.setattr(app.service, "reports_running", lambda session_id: session_id == sid)
    working = app.order(sid)
    assert (working["state"], working["running"], working["revisions"]) == ("working", True, 1)


def test_a_question_counts_only_while_the_service_still_waits_for_it(
    app: Factory, monkeypatch: Any
) -> None:
    sid = app.thread(_until(question_run(), "question_required"))
    monkeypatch.setattr(app.service, "reports_running", lambda session_id: True)

    # The log leaves the card open, but nothing waits on it (the app restarted).
    unheld = app.order(sid)
    assert (unheld["state"], unheld["question"]) == ("working", None)

    monkeypatch.setattr(app.service, "pending_questions", lambda session_id: ["question-1"])
    held = app.order(sid)
    assert held["state"] == "question"
    assert (held["question"]["id"], held["question"]["kind"]) == ("question-1", "question")
    assert [prompt["text"] for prompt in held["question"]["prompts"]] == [
        "Which format should the new file have?",
        "Which sections move?",
    ]

    # Answered: the log closes the card, whatever the service still lists.
    replay(app.store, sid, question_run()[len(_until(question_run(), "question_required")) :])
    monkeypatch.setattr(app.service, "reports_running", lambda session_id: False)
    after = app.order(sid)
    assert (after["state"], after["question"]) == ("delivered", None)


def test_an_approval_counts_while_the_service_holds_it(app: Factory, monkeypatch: Any) -> None:
    log = OrderLog()
    log.say("Publish")
    log.start_turn("turn-1")
    log.add(
        "approval_required", turn_id="turn-1", approval_id="approval-1", call_id="c1",
        name="Bash", input={"command": "git push"}, summary="git push", brief="Push main",
    )  # fmt: skip
    sid = app.thread(log.events)
    assert app.order(sid)["state"] == "stopped"

    monkeypatch.setattr(app.service, "pending_approvals", lambda session_id: ["approval-1"])
    row = app.order(sid)
    assert row["state"] == "question"
    assert row["question"] == {
        "id": "approval-1",
        "kind": "approval",
        "deferred": False,
        "asked_ms": log.events[-1]["ts_ms"],
        "prompts": [],
        "tool": "Bash",
        "summary": "Push main",
    }


def test_an_end_of_turn_question_and_a_plan_card_are_open_by_the_log_alone(app: Factory) -> None:
    asked = OrderLog()
    asked.say("Refactor")
    asked.start_turn("turn-1")
    asked.finish()
    asked.add(
        "question_required", turn_id="turn-1", question_id="q-end", asker="", deferred=True,
        questions=[{"question": "Ship it?", "options": [{"label": "Yes", "description": ""}]}],
    )  # fmt: skip
    question = app.order(app.thread(asked.events))
    # The turn is done and nothing runs; the open card still makes it a question.
    assert (question["state"], question["finished"]["status"]) == ("question", "done")
    assert (question["question"]["id"], question["question"]["deferred"]) == ("q-end", True)

    planned = OrderLog()
    planned.say("Plan the migration")
    planned.start_turn("turn-7")
    planned.text("The plan: ...")
    planned.finish()
    planned.add("plan_ready", turn_id="turn-7", build_mode="default")
    sid = app.thread(planned.events)
    plan = app.order(sid)
    assert (plan["state"], plan["question"]["kind"], plan["question"]["id"]) == (
        "question",
        "plan",
        "turn-7",
    )

    resolved = make_event("plan_resolved", {"turn_id": "turn-7", "decision": "build"})
    app.store.append_event(sid, resolved)
    assert app.order(sid)["state"] == "delivered"


# ------------------------------------------------------------ tracker reuse


class _Reads:
    """Records every ``list_events`` call of a store."""

    def __init__(self, store: AgentChatStore, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[str, int]] = []
        real = store.list_events

        def list_events(session_id: str, **kwargs: Any) -> list[dict[str, Any]]:
            self.calls.append((session_id, int(kwargs.get("after_seq", 0))))
            return real(session_id, **kwargs)

        monkeypatch.setattr(store, "list_events", list_events)


def test_the_second_request_reads_only_the_events_that_are_new(
    app: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = retry_run()
    cut = len(_until(events, "tool_result"))
    sid = app.thread(events[:cut])
    reads = _Reads(app.store, monkeypatch)

    first = app.order(sid)
    assert reads.calls == [(sid, 0)]
    assert (first["revisions"], first["seq"]) == (1, cut)

    # Nothing new: the kept tracker answers and the log is not read at all.
    assert app.order(sid) == {**first, "updated_ms": first["updated_ms"]}
    assert reads.calls == [(sid, 0)]

    replay(app.store, sid, events[cut:])
    second = app.order(sid)
    assert reads.calls == [(sid, 0), (sid, cut)]
    assert (second["revisions"], second["checks"], second["state"]) == (2, 2, "delivered")
    assert (second["check"]["passed"], second["check"]["revision"]) == (True, 2)
    assert second["seq"] == len(events)
    assert len(factory._TRACKERS) == 1  # noqa: SLF001


def test_a_new_tracker_starts_at_the_latest_turn_not_at_the_first_event(
    app: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = reconnect_log()
    second_message = [e for e in events if e["kind"] == "user_message"][1]
    sid = app.thread(events)
    reads = _Reads(app.store, monkeypatch)

    row = app.order(sid)
    assert reads.calls == [(sid, second_message["seq"] - 1)]
    assert row["order"]["number"] == 2
    assert row["order"]["text"] == "Now document the retry"
    assert (row["revisions"], row["state"]) == (1, "delivered")


def test_the_store_says_where_the_latest_turn_starts(app: Factory) -> None:
    empty = app.thread()
    assert app.store.latest_turn_window(empty) == (0, 0)
    assert app.store.last_seq(empty) == 0

    said = OrderLog()
    said.say("not started")
    assert app.store.latest_turn_window(app.thread(said.events)) == (0, 0)

    one = app.thread(normal_run())
    assert app.store.latest_turn_window(one) == (0, 0)
    assert app.store.last_seq(one) == len(normal_run())

    events = reconnect_log()
    second_message = [e for e in events if e["kind"] == "user_message"][1]
    assert app.store.latest_turn_window(app.thread(events)) == (second_message["seq"] - 1, 1)

    # A turn that no message came before (the agent was woken): it starts at itself.
    woken = OrderLog(after=events)
    woken.start_turn("turn-3")
    woken.finish()
    woken.start_turn("turn-4")
    three = app.thread(events + woken.events)
    assert app.store.latest_turn_window(three) == (second_message["seq"] - 1, 1)
    assert app.order(three)["order"]["number"] == 4


def test_a_cleared_conversation_drops_the_tracker_and_counts_from_one_again(
    app: Factory,
) -> None:
    sid = app.thread(reconnect_log())
    assert app.order(sid)["order"]["number"] == 2

    cleared = app.store.append_event(sid, make_event("conversation_cleared", {}))
    assert app.store.latest_turn_window(sid) == (cleared["seq"] - 1, 0)
    row = app.order(sid)
    assert (row["state"], row["order"], row["revisions"]) == ("idle", None, 0)

    app.store.append_event(sid, make_event("user_message", {"text": "Start over"}))
    app.store.append_event(sid, make_event("turn_started", {"turn_id": "turn-9"}))
    after = app.order(sid)
    assert (after["order"]["number"], after["order"]["text"]) == (1, "Start over")
    assert app.store.latest_turn_window(sid) == (cleared["seq"], 0)


def test_a_log_that_starts_over_under_the_same_id_drops_the_tracker(app: Factory) -> None:
    sid = app.thread(normal_run())
    assert app.order(sid)["revisions"] == 3

    app.store.delete_session(sid)
    app.thread(session_id=sid)
    row = app.order(sid)
    assert (row["state"], row["order"], row["revisions"], row["seq"]) == ("idle", None, 0, 0)


def test_only_the_most_recently_read_trackers_are_kept(app: Factory) -> None:
    kept = factory._Trackers(limit=2)  # noqa: SLF001
    sessions = [app.store.get_session(app.thread(normal_run())) for _ in range(3)]
    for session in sessions:
        assert session is not None
        assert kept.read(app.store, session).snapshot["revisions"] == 3
    assert len(kept) == 2


# ---------------------------------------------------------------- artifacts


@pytest.fixture()
def made(app: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A thread whose order named five files; the files exist as the test needs them."""
    # The test's own folders live inside the system temp folder, which a
    # thread may show files from. Narrow that to one scratch folder.
    scratch = (tmp_path / "scratch").resolve()
    scratch.mkdir()
    monkeypatch.setattr(factory, "temp_roots", lambda: (scratch,))

    start_ms = now_ms() - 60_000
    folder = app.folder
    (folder / "out").mkdir()
    files = {
        "page": folder / "report.html",
        "chart": folder / "out" / "chart.png",
        "model": folder / "model.glb",
        "old": folder / "old.png",
        "secret": tmp_path / "outside" / "secret.png",
    }
    files["secret"].parent.mkdir()
    files["page"].write_text("<h1>Sales</h1><script>draw()</script>", encoding="utf-8")
    files["chart"].write_bytes(b"\x89PNG chart")
    files["model"].write_bytes(b"glTF model bytes")
    files["old"].write_bytes(b"\x89PNG old")
    files["secret"].write_bytes(b"\x89PNG secret")
    # Each file its own time, so the order of the list is certain.
    for offset, name in enumerate(("page", "chart", "model", "secret"), start=1):
        stamp = (start_ms + offset * 10_000) / 1000
        os.utime(files[name], (stamp, stamp))
    before = (start_ms - 3_600_000) / 1000
    os.utime(files["old"], (before, before))

    sid = app.thread(artifact_run(start_ms))
    return {"sid": sid, "files": files, "scratch": scratch, "start_ms": start_ms}


def test_only_files_of_this_order_inside_the_thread_folder_are_listed(
    app: Factory, made: dict[str, Any]
) -> None:
    sid = made["sid"]
    artifacts = app.order(sid)["artifacts"]

    # Newest file first. ``old.png`` is older than the order; ``secret.png``
    # lies outside the folder; the web address and the file that was only
    # read were never candidates.
    assert [(a["kind"], a["name"], a["path"]) for a in artifacts] == [
        ("model", "model.glb", "model.glb"),
        ("image", "chart.png", "out/chart.png"),
        ("page", "report.html", "report.html"),
    ]
    for artifact in artifacts:
        assert set(artifact) == {"id", "kind", "name", "path", "size", "modified_ms", "url"}
        assert len(artifact["id"]) == 12
        assert artifact["url"] == f"{ORDERS}/{sid}/artifacts/{artifact['id']}"
        assert artifact["modified_ms"] > made["start_ms"]
    assert artifacts[1]["size"] == len(b"\x89PNG chart")


def test_a_picture_and_a_model_are_served_as_data(app: Factory, made: dict[str, Any]) -> None:
    by_name = {a["name"]: a for a in app.order(made["sid"])["artifacts"]}

    picture = app.client.get(by_name["chart.png"]["url"])
    assert picture.status_code == 200 and picture.content == b"\x89PNG chart"
    assert picture.headers["content-type"] == "image/png"
    assert picture.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" not in picture.headers

    model = app.client.get(by_name["model.glb"]["url"])
    assert model.status_code == 200 and model.content == b"glTF model bytes"
    assert model.headers["content-type"] == "model/gltf-binary"
    assert model.headers["x-content-type-options"] == "nosniff"


def test_a_page_is_served_in_the_apps_locked_page_policy(
    app: Factory, made: dict[str, Any]
) -> None:
    page = next(a for a in app.order(made["sid"])["artifacts"] if a["kind"] == "page")
    response = app.client.get(page["url"])
    assert response.status_code == 200
    assert response.text == "<h1>Sales</h1><script>draw()</script>" + PAGE_LINKS_SCRIPT
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["content-security-policy"] == ARTIFACT_PAGE_CSP
    assert "sandbox allow-scripts" in response.headers["content-security-policy"]
    assert "connect-src 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_an_unknown_id_and_a_file_that_no_longer_passes_are_not_served(
    app: Factory, made: dict[str, Any]
) -> None:
    sid, files = made["sid"], made["files"]
    chart = next(a for a in app.order(sid)["artifacts"] if a["name"] == "chart.png")

    assert app.client.get(f"{ORDERS}/{sid}/artifacts/000000000000").status_code == 404
    assert app.client.get(f"{ORDERS}/no-such-thread/artifacts/{chart['id']}").status_code == 404
    other = app.thread(normal_run())
    assert app.client.get(f"{ORDERS}/{other}/artifacts/{chart['id']}").status_code == 404

    # The check runs again on every fetch: a file that is gone is not served.
    files["chart"].unlink()
    assert app.client.get(chart["url"]).status_code == 404
    assert "chart.png" not in {a["name"] for a in app.order(sid)["artifacts"]}


def test_a_file_outside_the_folder_and_the_temp_folder_is_never_reached(
    app: Factory, made: dict[str, Any], tmp_path: Path
) -> None:
    sid, files = made["sid"], made["files"]
    assert files["secret"].is_file()
    listed = {a["name"] for a in app.order(sid)["artifacts"]}
    assert "secret.png" not in listed and "old.png" not in listed

    # Named by its full path it is still outside.
    log = OrderLog(after=artifact_run(made["start_ms"]))
    log.say("And the other one")
    log.start_turn("turn-2")
    log.text(f"It is at `{files['secret']}` and at ../outside/secret.png")
    replay(app.store, sid, log.events)
    assert app.order(sid)["artifacts"] == []


def test_a_file_in_the_temp_folder_is_shown_under_its_name(
    app: Factory, made: dict[str, Any]
) -> None:
    sid, scratch = made["sid"], made["scratch"]
    shot = scratch / "shot.svg"
    shot.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    log = OrderLog(start_ms=now_ms() - 30_000, after=None)
    log.say("Draw it")
    log.start_turn("turn-1")
    log.call("c1", "Bash", {"command": f'python draw.py --out "{shot}"'})
    other = app.thread(log.events)

    (artifact,) = app.order(other)["artifacts"]
    assert (artifact["kind"], artifact["name"]) == ("image", "shot.svg")
    assert artifact["path"] == "shot.svg"
    response = app.client.get(artifact["url"])
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    # An SVG can carry script: it is shown under the no-script policy.
    assert response.headers["content-security-policy"] == VIEW_HEADER_CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    assert sid != other


def test_a_link_that_leaves_the_folder_is_not_followed(
    app: Factory, made: dict[str, Any]
) -> None:
    sid, files = made["sid"], made["files"]
    link = app.folder / "model.glb"
    link.unlink()
    try:
        link.symlink_to(files["secret"])
    except OSError:
        pytest.skip("this account may not create symlinks")
    assert "model.glb" not in {a["name"] for a in app.order(sid)["artifacts"]}


def test_a_file_that_is_too_large_or_not_a_file_is_not_listed(
    app: Factory, made: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, files = made["sid"], made["files"]
    monkeypatch.setitem(factory._MAX_BYTES, "page", 10)  # noqa: SLF001
    files["chart"].unlink()
    files["chart"].mkdir()
    assert [a["name"] for a in app.order(sid)["artifacts"]] == ["model.glb"]


def test_a_thread_on_another_computer_shows_no_files_of_this_one(
    app: Factory, made: dict[str, Any]
) -> None:
    remote = app.thread(artifact_run(made["start_ms"]), computer_id="box-1")
    row = app.order(remote)
    assert row["artifacts"] == [] and row["revisions"] == 1
    path = row["changed"][0]["path"]
    answer = app.client.get(f"{ORDERS}/{remote}/file", params={"path": path}).json()
    assert (answer["path"], answer["exists"], answer["text"]) == (path, False, "")
    assert (answer["truncated"], answer["modified_ms"]) == (False, 0)


# --------------------------------------------------------------- changed file


def test_a_changed_file_is_read_as_it_is_now(app: Factory) -> None:
    sid = app.thread(normal_run())
    (app.folder / "src").mkdir()
    target = app.folder / "src" / "uploader.py"
    # Bytes, not ``write_text``: on Windows that would store other line ends.
    target.write_bytes("RETRIES = 3\n# naïve café\n".encode())

    response = app.client.get(f"{ORDERS}/{sid}/file", params={"path": "src/uploader.py"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"path", "exists", "text", "truncated", "modified_ms"}
    assert (body["path"], body["exists"], body["truncated"]) == ("src/uploader.py", True, False)
    assert body["text"] == "RETRIES = 3\n# naïve café\n"
    assert body["modified_ms"] == int(target.stat().st_mtime * 1000)

    # Changed by the order, but not on disk (any more).
    gone = app.client.get(f"{ORDERS}/{sid}/file", params={"path": "tests/test_uploader.py"})
    assert gone.json() == {
        "path": "tests/test_uploader.py",
        "exists": False,
        "text": "",
        "truncated": False,
        "modified_ms": 0,
    }


def test_a_path_the_order_did_not_change_is_not_read(app: Factory) -> None:
    sid = app.thread(normal_run())
    (app.folder / "secrets.env").write_text("TOKEN=1", encoding="utf-8")
    (app.folder / "src").mkdir()
    (app.folder / "src" / "uploader.py").write_text("x", encoding="utf-8")

    def status(path: str, thread: str = sid) -> int:
        return app.client.get(f"{ORDERS}/{thread}/file", params={"path": path}).status_code

    assert status("src/uploader.py") == 200
    assert status("secrets.env") == 404
    # The match is exact: another spelling of a changed path is another path.
    assert status("./src/uploader.py") == 404
    assert status("src/../secrets.env") == 404
    assert status(str(app.folder / "src" / "uploader.py")) == 404
    assert status("src/uploader.py", "no-such-thread") == 404
    assert app.client.get(f"{ORDERS}/{sid}/file").status_code == 422

    # A new order forgets the files of the one before it.
    log = OrderLog(after=normal_run())
    log.say("Next")
    log.start_turn("turn-2")
    replay(app.store, sid, log.events)
    assert status("src/uploader.py") == 404


def test_a_long_file_is_cut_and_bytes_that_are_no_text_do_not_fail(
    app: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = app.thread(normal_run())
    (app.folder / "src").mkdir()
    target = app.folder / "src" / "uploader.py"
    monkeypatch.setattr(factory, "MAX_FILE_CHARS", 10)

    target.write_text("a" * 500, encoding="utf-8")
    body = app.client.get(f"{ORDERS}/{sid}/file", params={"path": "src/uploader.py"}).json()
    assert (body["text"], body["truncated"]) == ("a" * 10, True)

    target.write_bytes(b"ok\xff\xfe")
    body = app.client.get(f"{ORDERS}/{sid}/file", params={"path": "src/uploader.py"}).json()
    assert (body["text"], body["truncated"]) == ("ok��", False)


# ------------------------------------------------- files changed by a command


def _git(folder: Path, *args: str) -> None:
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=str(folder),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


@pytest.fixture()
def repo(app: Factory) -> Path:
    """The thread's folder as a Git repository with one committed file."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    (app.folder / "textutil.py").write_bytes(b"def shout(text):\n    return text.upper()\n")
    (app.folder / "other.py").write_bytes(b"X = 1\n")
    _git(app.folder, "init", "-q")
    _git(app.folder, "add", "-A")
    _git(app.folder, "commit", "-q", "-m", "start")
    return app.folder


def _shell_turn(command: str, output: str, *, finish: bool = True) -> list[dict[str, Any]]:
    from tests.fakes.factory_orders import OrderLog

    log = OrderLog()
    log.say("Add slugify")
    log.start_turn("turn-1")
    log.run("c1", command, output)
    if finish:
        log.finish()
    return log.events


def test_a_file_written_by_a_command_is_a_change_with_gits_lines(app: Factory, repo: Path) -> None:
    command = (
        "cat > textutil.py <<'EOF'\n...\nEOF\n"
        "cat > test_textutil.py <<'EOF'\n...\nEOF\npython -m pytest -q"
    )
    events = _shell_turn(command, "2 passed in 0.10s")
    sid = app.thread(events)
    # What the command did, as the folder shows it: one file changed, one new, one untouched.
    (repo / "textutil.py").write_bytes(b"def shout(text):\n    return text.upper() + '!'\n")
    (repo / "test_textutil.py").write_bytes(b"def test_it():\n    assert True\n")
    # The scenario has a clock of its own: the files are written while its command runs.
    written_s = (events[2]["ts_ms"] + 200) / 1000
    for name in ("textutil.py", "test_textutil.py"):
        os.utime(repo / name, (written_s, written_s))

    row = app.order(sid)
    assert (row["revisions"], row["files"]) == (2, 2)
    by_path = {revision["path"]: revision for revision in row["changed"]}
    assert set(by_path) == {"textutil.py", "test_textutil.py"}
    changed = by_path["textutil.py"]
    assert (changed["source"], changed["tool"], changed["call_id"]) == ("disk", "Bash", "c1")
    assert (changed["added"], changed["removed"], changed["created"]) == (1, 1, False)
    assert {"kind": "add", "text": "    return text.upper() + '!'"} in changed["lines"]
    assert {"kind": "del", "text": "    return text.upper()"} in changed["lines"]
    assert by_path["test_textutil.py"]["created"] is True
    assert sorted(revision["number"] for revision in row["changed"]) == [1, 2]
    assert row["revision"]["path"] in by_path
    assert len(row["lineage"]) == 2
    # The file route reads such a file too, and still nothing the order did not change.
    assert app.client.get(f"{ORDERS}/{sid}/file", params={"path": "textutil.py"}).json()["exists"]
    assert app.client.get(f"{ORDERS}/{sid}/file", params={"path": "other.py"}).status_code == 404


def test_a_change_whose_call_named_only_the_file_gets_gits_lines(app: Factory, repo: Path) -> None:
    """Antigravity's ``edit_file`` and Codex's change list name the file, not the change."""
    from tests.fakes.factory_orders import OrderLog

    (repo / "textutil.py").write_bytes(b"def shout(text):\n    return text.upper() + '?'\n")
    log = OrderLog()
    log.say("Ask, do not shout")
    log.start_turn("turn-1")
    log.call("e1", "edit_file", {"Path": str(repo / "textutil.py")})
    log.result("e1", "Edited")
    log.call("e2", "Edit", {"changes": [{"path": "missing.py", "kind": "update"}]})
    log.result("e2", "update: missing.py")
    log.finish()
    sid = app.thread(log.events)

    row = app.order(sid)
    by_name = {Path(revision["path"]).name: revision for revision in row["changed"]}
    edited = by_name["textutil.py"]
    assert (edited["named_only"], edited["lines_from"]) == (True, "git")
    assert (edited["added"], edited["removed"]) == (1, 1)
    assert {"kind": "add", "text": "    return text.upper() + '?'"} in edited["lines"]
    # A named file that is not there has no lines, and nothing is made up for it.
    assert "lines" not in by_name["missing.py"]
    assert by_name["missing.py"]["named_only"] is True


def test_a_named_file_that_did_not_change_or_is_older_than_the_order_is_no_change(
    app: Factory, repo: Path
) -> None:
    # ``other.py`` is named and unchanged; ``old.py`` changed long before the order.
    old = repo / "old.py"
    old.write_bytes(b"OLD = 1\n")
    os.utime(old, (1_000_000_000, 1_000_000_000))
    sid = app.thread(_shell_turn("cat other.py old.py textutil.py", "X = 1"))
    row = app.order(sid)
    assert (row["revisions"], row["changed"], row["revision"]) == (0, [], None)


def test_a_folder_that_is_no_repository_shows_no_such_changes(app: Factory) -> None:
    events = _shell_turn("echo x > notes.txt", "")
    sid = app.thread(events)
    (app.folder / "notes.txt").write_bytes(b"x\n")
    written_s = (events[2]["ts_ms"] + 200) / 1000
    os.utime(app.folder / "notes.txt", (written_s, written_s))
    assert app.order(sid)["revisions"] == 0


def test_a_check_is_current_until_a_change_is_newer_than_it(app: Factory, repo: Path) -> None:
    command = "cat > textutil.py <<'EOF'\nEOF\npython -m pytest -q"
    sid = app.thread(_shell_turn(command, "1 passed in 0.1s"))
    target = repo / "textutil.py"
    target.write_bytes(b"def shout(text):\n    return text\n")
    # Written before the check's result came back: the check speaks for it.
    check_ms = app.order(sid)["check"]["at_ms"]
    os.utime(target, ((check_ms - 500) / 1000, (check_ms - 500) / 1000))
    app.store.append_event(sid, make_event("notice", {"kind": "tick"}))
    assert app.order(sid)["check"]["current"] is True
    # Written again after it: the check is older than the work.
    os.utime(target, ((check_ms + 5_000) / 1000, (check_ms + 5_000) / 1000))
    app.store.append_event(sid, make_event("notice", {"kind": "tick"}))
    row = app.order(sid)
    assert (row["check"]["current"], row["revisions"]) == (False, 1)


def test_a_working_threads_folder_is_not_read_again_at_every_event(
    app: Factory, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui.web.agent_chat_routes import factory_disk

    events = _shell_turn("cat > textutil.py <<'EOF'\nEOF", "", finish=False)
    sid = app.thread(events)
    monkeypatch.setattr(agent_chat_routes, "_reported_running", lambda svc, session_id: True)
    scans: list[str] = []
    real = factory_disk.workspace_changes
    monkeypatch.setattr(
        factory_disk, "workspace_changes", lambda *a, **k: scans.append("scan") or real(*a, **k)
    )
    target = repo / "textutil.py"
    target.write_bytes(b"def shout(text):\n    return text\n")
    written_s = (events[2]["ts_ms"] + 200) / 1000
    os.utime(target, (written_s, written_s))

    assert app.order(sid)["revisions"] == 1
    # More events of the running turn: the earlier reading stands, no second Git call.
    app.store.append_event(sid, make_event("notice", {"kind": "tick"}))
    app.store.append_event(sid, make_event("notice", {"kind": "tick"}))
    assert app.order(sid)["revisions"] == 1
    assert scans == ["scan"]
    # The turn ends: the folder is read once more, at once.
    app.store.append_event(
        sid, make_event("turn_finished", {"turn_id": "turn-1", "status": "done", "error": None})
    )
    assert app.order(sid)["finished"]["status"] == "done"
    assert scans == ["scan", "scan"]
