"""State and gate answers of a Devin thread over HTTP, without starting Devin."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.devin_gates import (
    DevinFolderGateStatus,
    check_local_devin_folder,
)
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.ui.web.agent_chat_routes import router


@pytest.fixture(autouse=True)
def _devin_is_never_started(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden() -> None:
        raise AssertionError("reading state or answering a dialog must not resolve Devin")

    monkeypatch.setattr("dodaios.workspace.devin_cli.resolve_devin_binary", forbidden)


def _git_init(folder: Path) -> None:
    subprocess.run(
        ["git", "init", "-q"], cwd=folder, check=True, creationflags=NO_WINDOW_CREATIONFLAGS
    )


class _Api:
    def __init__(self, tmp_path: Path, provider: str, *, cwd: Path | None = None) -> None:
        self.work = tmp_path / "work"
        self.work.mkdir(exist_ok=True)
        app = FastAPI()
        app.include_router(router)
        self.service = AgentChatService(AgentChatStore(":memory:"))
        app.state.agent_chat = self.service
        self.store = self.service.store
        self.store.create_session(
            provider=provider,
            model="",
            effort="",
            cwd=str(cwd or self.work),
            permission_mode="ask",
            session_id="thread",
        )
        self.client = TestClient(app)
        self.url = "/api/agent-chat/sessions/thread/devin"

    def state(self) -> dict[str, Any]:
        response = self.client.get(self.url)
        assert response.status_code == 200, response.text
        return response.json()

    def trust(self, digest: str) -> Any:
        return self.client.put(f"{self.url}/folder-trust", json={"settings_digest": digest})

    def consent(self, state: dict[str, Any], choice: str = "send") -> Any:
        cloud = state["cloud"]
        return self.client.put(
            f"{self.url}/cloud-consent",
            json={
                "history_choice": choice,
                "history_decided_through_seq": cloud["history_decided_through_seq"],
                "repository_warnings": cloud["repository_warnings"],
                "repository_check_digest": cloud["repository_check_digest"],
            },
        )

    def settings(self, text: str) -> None:
        path = self.work / ".devin" / "config.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def gate(self) -> DevinFolderGateStatus:
        return check_local_devin_folder(self.store, self.work).status


def test_state_reports_the_trust_question_and_trusting_answers_it(tmp_path: Path) -> None:
    api = _Api(tmp_path, "devin")
    api.settings("{}")

    state = api.state()
    assert state["mode"] == "ask"
    assert state["folder_trust"]["required"] is True
    digest = state["folder_trust"]["settings_digest"]
    assert len(digest) == 64

    assert api.trust(digest).json() == {"trusted": True}
    assert api.trust(digest).status_code == 200
    assert api.gate() is DevinFolderGateStatus.READY
    assert api.state()["folder_trust"]["required"] is False


def test_trust_is_refused_when_the_settings_changed_under_the_dialog(tmp_path: Path) -> None:
    api = _Api(tmp_path, "devin")
    api.settings("first")
    digest = api.state()["folder_trust"]["settings_digest"]
    api.settings("second")

    assert api.trust(digest).status_code == 409
    assert api.gate() is DevinFolderGateStatus.TRUST_REQUIRED


def test_trust_shown_for_one_folder_never_trusts_another(tmp_path: Path) -> None:
    api = _Api(tmp_path, "devin")
    api.settings("same")
    digest = api.state()["folder_trust"]["settings_digest"]
    other = tmp_path / "other"
    (other / ".devin").mkdir(parents=True)
    (other / ".devin" / "config.json").write_text("same", encoding="utf-8")
    api.store.update_session("thread", cwd=str(other))

    assert api.trust(digest).status_code == 409


def test_cloud_state_lists_what_stays_behind_and_consent_records_both_answers(
    tmp_path: Path,
) -> None:
    api = _Api(tmp_path, "devin-cloud")
    _git_init(api.work)
    api.store.append_event("thread", make_event("turn_started", {"runner": "codex-cli"}))

    state = api.state()
    cloud = state["cloud"]
    assert cloud["history_choice_required"] is True
    assert cloud["history_choice"] == ""
    assert cloud["repository_warnings"] == ["no_remote"]
    assert cloud["may_still_be_working"] is False

    response = api.consent(state, "omit")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "recorded": True,
        "history_decided_through_seq": cloud["history_decided_through_seq"],
    }
    saved = api.store.devin_thread_state("thread")
    assert saved.history_choice == "omit"
    assert saved.cloud_git_consent_digest == cloud["repository_check_digest"]
    assert api.consent(state, "omit").status_code == 200
    assert api.state()["cloud"]["history_choice_required"] is False


def test_consent_is_refused_after_another_local_turn(tmp_path: Path) -> None:
    api = _Api(tmp_path, "devin-cloud")
    api.store.append_event("thread", make_event("turn_started", {"runner": "codex-cli"}))
    state = api.state()
    api.store.append_event("thread", make_event("turn_started", {"runner": "devin-cli"}))

    assert api.consent(state).status_code == 409
    saved = api.store.devin_thread_state("thread")
    assert saved.history_choice == "" and saved.cloud_git_consent_digest == ""


def test_consent_is_refused_after_the_repository_changed(tmp_path: Path) -> None:
    api = _Api(tmp_path, "devin-cloud")
    _git_init(api.work)
    state = api.state()
    (api.work / "new.txt").write_text("new", encoding="utf-8")

    assert api.consent(state).status_code == 409


def test_a_session_that_may_still_work_is_reported_without_repository_questions(
    tmp_path: Path,
) -> None:
    api = _Api(tmp_path, "devin-cloud")
    api.store.save_devin_thread_state(
        "thread", cloud_session_id="cloud-1", cloud_url="https://app.devin.ai/sessions/a"
    )

    cloud = api.state()["cloud"]

    assert cloud["may_still_be_working"] is True and cloud["end_confirmed"] is False
    assert cloud["session_id"] == "cloud-1"
    assert cloud["url"] == "https://app.devin.ai/sessions/a"
    assert cloud["repository_warnings"] == []
    api.store.confirm_devin_cloud_end("thread")
    ended = api.state()["cloud"]
    assert ended["end_confirmed"] is True and ended["may_still_be_working"] is False


def test_answers_belong_to_the_matching_entry(tmp_path: Path) -> None:
    local = _Api(tmp_path, "devin")
    assert local.consent(local.state()).status_code == 400
    cloud = _Api(tmp_path, "devin-cloud")
    assert cloud.trust("a" * 64).status_code == 400
    other = _Api(tmp_path, "claude-api")
    assert other.client.get(other.url).status_code == 400
    assert other.client.get("/api/agent-chat/sessions/missing/devin").status_code == 404


@pytest.mark.parametrize("path", ["folder-trust", "cloud-consent"])
def test_the_gate_answers_are_marked_as_needing_the_persons_confirmation(
    tmp_path: Path, path: str
) -> None:
    api = _Api(tmp_path, "devin")

    schema = api.client.app.openapi()["paths"]
    operation = schema[f"/api/agent-chat/sessions/{{session_id}}/devin/{path}"]["put"]

    assert operation["x-jarvis-dangerous"] is True


def test_state_says_whether_a_send_still_needs_the_persons_answer(tmp_path: Path) -> None:
    api = _Api(tmp_path, "devin-cloud")
    _git_init(api.work)
    state = api.state()
    assert state["cloud"]["send_confirmation_required"] is True

    assert api.consent(state).status_code == 200

    after = api.state()["cloud"]
    assert after["send_confirmation_required"] is False
    assert after["repository_warnings"] == ["no_remote"]


@pytest.mark.parametrize(
    ("printed", "signed_in"),
    [("Logged in (via Devin).", True), ("Not logged in.", False), (None, None)],
)
def test_state_reports_the_sign_in_when_the_cli_can_say(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    printed: str | None,
    signed_in: bool | None,
) -> None:
    monkeypatch.setattr("dodaios.workspace.devin_cli._run", lambda *_a: printed)

    assert _Api(tmp_path, "devin").state()["signed_in"] is signed_in
