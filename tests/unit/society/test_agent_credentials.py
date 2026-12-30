"""Credentials an agent asks for: a secure field, a vault, and a value the agent never sees."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dodaios.agent_chat.credential_requests import (
    MAX_REQUESTS_PER_TURN,
    CredentialSpec,
    TooManyCredentialRequests,
)
from dodaios.agent_chat.service import AgentChatService, _Running
from dodaios.agent_chat.store import AgentChatStore
from dodaios.society import credentials
from dodaios.society.credential_tool import CREDENTIAL_TOOL_NAME, RequestCredentialTool
from dodaios.society.credentials import CredentialError, CredentialVault, validate_env_name
from dodaios.society.shell import ShellResult
from tests.fakes.fake_secret_store import FakeSecretStore

SECRET = "ghp_" + "s3cr3t" * 6
SID = "society:ada"


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CredentialVault:
    store = CredentialVault(tmp_path / "credentials", secrets=FakeSecretStore())
    monkeypatch.setattr(credentials, "current_vault", lambda: store)
    return store


# ------------------------------------------------------------------ vault


def test_env_names_are_conventional_and_never_system_variables() -> None:
    assert validate_env_name(" GITHUB_TOKEN ") == "GITHUB_TOKEN"
    system = ("PATH", "SYSTEMROOT", "LD_PRELOAD", "LD_AUDIT", "GLIBC_TUNABLES", "BASH_ENV", "ENV")
    app = ("JARVIS_CONTROL_API_KEY", "DODAIOS_CONFIG", "DODAIOSCTL_URL")  # both spellings
    for bad in ("github_token", "1TOKEN", "A", "", *system, *app):
        with pytest.raises(CredentialError):
            validate_env_name(bad)


def test_the_index_holds_names_and_the_store_holds_values(vault: CredentialVault) -> None:
    info = vault.store("ada", "GITHUB_TOKEN", f"  {SECRET}  ", label="GitHub token")
    assert info.env == "GITHUB_TOKEN" and info.label == "GitHub token"
    assert vault.has("ada", "GITHUB_TOKEN") and not vault.has("bob", "GITHUB_TOKEN")
    assert [row.env for row in vault.list("ada")] == ["GITHUB_TOKEN"]
    assert vault.values("ada") == {"GITHUB_TOKEN": SECRET}
    index = next((vault._root).glob("*.json")).read_text(encoding="utf-8")
    assert SECRET not in index and "GitHub token" in index
    assert vault.delete("ada", "GITHUB_TOKEN")
    assert not vault.delete("ada", "GITHUB_TOKEN")
    assert vault.values("ada") == {} and vault.list("ada") == []


def test_bad_values_are_refused(tmp_path: Path) -> None:
    vault = CredentialVault(tmp_path, secrets=FakeSecretStore())
    for bad in ("", "   ", "two\nlines", "x" * 20_000):
        with pytest.raises(CredentialError):
            vault.store("ada", "API_KEY", bad)
    refusing = CredentialVault(tmp_path, secrets=FakeSecretStore(refuse=True))
    with pytest.raises(CredentialError):
        refusing.store("ada", "API_KEY", SECRET)
    assert refusing.list("ada") == []


def test_encoded_forms_and_nested_secrets_are_masked(vault: CredentialVault) -> None:
    import base64
    from urllib.parse import quote

    vault.store("ada", "GITHUB_TOKEN", SECRET)
    vault.store("ada", "GITHUB_PREFIX", SECRET[:12])  # a shorter secret inside the longer one
    printed = " ".join([
        SECRET,
        base64.b64encode(SECRET.encode()).decode(),
        base64.b64encode((SECRET + "\n").encode()).decode(),
        quote(SECRET + "/x", safe=""),
    ])
    masked = vault.redact("ada", printed)
    assert SECRET[:12] not in masked and "s3cr3t" not in masked
    assert masked.startswith("[credential GITHUB_TOKEN] ")


def test_a_vanished_store_entry_is_not_available(tmp_path: Path) -> None:
    secrets = FakeSecretStore()
    vault = CredentialVault(tmp_path, secrets=secrets)
    vault.store("ada", "GITHUB_TOKEN", SECRET)
    secrets.values.clear()  # the OS credential store lost it
    fresh = CredentialVault(tmp_path, secrets=secrets)
    assert [row.env for row in fresh.list("ada")] == ["GITHUB_TOKEN"]
    assert not fresh.has("ada", "GITHUB_TOKEN")


def test_a_save_during_a_load_is_never_lost(tmp_path: Path) -> None:
    class SlowStore(FakeSecretStore):
        armed = False

        def get(self, slot: str) -> str | None:
            if self.armed:
                self.armed = False
                # Another caller saves while this load reads the store.
                vault.store("ada", "DISCORD_BOT_TOKEN", "d" * 30)
            return super().get(slot)

    secrets = SlowStore()
    CredentialVault(tmp_path, secrets=secrets).store("ada", "GITHUB_TOKEN", SECRET)
    vault = CredentialVault(tmp_path, secrets=secrets)
    secrets.armed = True
    assert vault.values("ada") == {"GITHUB_TOKEN": SECRET, "DISCORD_BOT_TOKEN": "d" * 30}


def test_values_are_masked_everywhere_in_a_payload(vault: CredentialVault) -> None:
    vault.store("ada", "GITHUB_TOKEN", SECRET)
    vault.store("ada", "PIN_CODE", "1234")  # too short to mask without eating numbers
    payload = {"output": f"token={SECRET}", "list": [SECRET, 1234], "keep": "1234"}
    redacted = vault.redact_payload("ada", payload)
    assert redacted == {
        "output": "token=[credential GITHUB_TOKEN]",
        "list": ["[credential GITHUB_TOKEN]", 1234],
        "keep": "1234",
    }
    clean = {"output": "nothing secret"}
    assert vault.redact_payload("ada", clean) is clean
    assert vault.redact_payload("bob", payload) is payload


def test_values_load_from_the_store_once(tmp_path: Path) -> None:
    secrets = FakeSecretStore()
    CredentialVault(tmp_path, secrets=secrets).store("ada", "GITHUB_TOKEN", SECRET)
    secrets.reads = 0
    fresh = CredentialVault(tmp_path, secrets=secrets)  # a new process
    assert not fresh.is_loaded("ada")
    assert fresh.values("ada") == {"GITHUB_TOKEN": SECRET}
    fresh.values("ada")
    assert secrets.reads == 1 and fresh.is_loaded("ada")


# ------------------------------------------------------------------ the card


async def _service_with_turn(tmp_path: Path, session_id: str = SID):
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Testo")
    session = svc.store.create_session(
        provider="fakeprov",
        model="m",
        effort="high",
        cwd=str(tmp_path),
        session_id=session_id,
        surface="society",
    )
    run = _Running("turn-1", asyncio.Event())
    run.task = asyncio.create_task(asyncio.sleep(3600))
    svc._running[session.session_id] = run
    return svc, session.session_id, run.task


async def _next(q: asyncio.Queue, kind: str) -> dict[str, Any]:
    while True:
        ev = await asyncio.wait_for(q.get(), timeout=5)
        if ev["kind"] == kind:
            return ev["payload"]


def _logged(svc: AgentChatService, sid: str) -> str:
    return json.dumps(svc.store.list_events(sid), ensure_ascii=False)


_SPEC = CredentialSpec.build(
    "GITHUB_TOKEN", "GitHub token", "To open the pull request.", "ghp_…"
)


async def test_the_value_goes_to_save_and_never_into_the_chat(tmp_path: Path, vault) -> None:
    svc, sid, task = await _service_with_turn(tmp_path)
    q = svc.subscribe(sid)
    saved: list[str] = []
    rid = await svc.open_credential_request(sid, _SPEC, saved.append, asker="Ada")
    card = await _next(q, "credential_required")
    assert card["request_id"] == rid and card["env"] == "GITHUB_TOKEN"
    assert card["asker"] == "Ada" and card["placeholder"] == "ghp_…"
    assert svc.pending_credential_requests(sid) == [rid]
    assert not await svc.submit_credential("other", rid, SECRET)
    assert await svc.submit_credential(sid, rid, SECRET)
    assert saved == [SECRET]
    resolved = await _next(q, "credential_resolved")
    assert resolved == {
        "turn_id": "turn-1", "request_id": rid, "env": "GITHUB_TOKEN", "status": "saved"
    }
    assert await svc.wait_credential_request(sid, rid, 1) == "saved"
    assert await svc.submit_credential(sid, rid, SECRET)  # a lost success receipt is retryable
    assert saved == [SECRET]
    assert SECRET not in _logged(svc, sid)
    task.cancel()


async def test_a_refused_value_keeps_the_field_open(tmp_path: Path) -> None:
    svc, sid, task = await _service_with_turn(tmp_path)

    def save(value: str) -> None:
        raise CredentialError("the credential is empty")

    rid = await svc.open_credential_request(sid, _SPEC, save)
    with pytest.raises(ValueError):
        await svc.submit_credential(sid, rid, " ")
    assert svc.pending_credential_requests(sid) == [rid]
    task.cancel()


async def test_only_explicit_decline_closes_an_unsaved_field(tmp_path: Path) -> None:
    svc, sid, task = await _service_with_turn(tmp_path)
    q = svc.subscribe(sid)
    declined = await svc.open_credential_request(sid, _SPEC, lambda _v: None)
    assert await svc.decline_credential(sid, declined)
    assert await svc.wait_credential_request(sid, declined, 1) == "declined"
    late = await svc.open_credential_request(sid, _SPEC, lambda _v: None, timeout_s=0.05)
    assert await svc.wait_credential_request(sid, late, 0.1) is None
    assert (await _next(q, "credential_resolved"))["status"] == "declined"
    assert svc.pending_credential_requests(sid) == [late]
    task.cancel()
    svc2, sid2, task2 = await _service_with_turn(tmp_path, "society:bob")
    open_rid = await svc2.open_credential_request(sid2, _SPEC, lambda _v: None)
    svc2._cancel_questions(sid2)  # what a finished or stopped turn runs
    assert svc2.pending_credential_requests(sid2) == [open_rid]
    assert await svc2.wait_credential_request(sid2, open_rid, 0) is None
    assert await svc2.submit_credential(sid2, open_rid, SECRET)
    task2.cancel()


async def test_a_turn_runs_out_of_fields_and_needs_a_turn(tmp_path: Path) -> None:
    svc, sid, task = await _service_with_turn(tmp_path)
    for index in range(MAX_REQUESTS_PER_TURN):
        await svc.open_credential_request(
            sid, CredentialSpec.build(f"TOKEN_{index}", "Token"), lambda _v: None,
        )
    with pytest.raises(TooManyCredentialRequests):
        await svc.open_credential_request(sid, _SPEC, lambda _v: None)
    task.cancel()
    idle = AgentChatService(AgentChatStore(":memory:"))
    with pytest.raises(RuntimeError):
        await idle.open_credential_request("society:ada", _SPEC, lambda _v: None)


async def test_a_printed_value_is_masked_in_the_chat_log(tmp_path: Path, vault) -> None:
    vault.store("ada", "GITHUB_TOKEN", SECRET)
    svc, sid, task = await _service_with_turn(tmp_path)
    from dodaios.agent_chat.events import make_event

    await svc._emit(
        sid,
        make_event(
            "tool_result",
            {"turn_id": "turn-1", "call_id": "c1", "output": f"echo -> {SECRET}"},
        ),
    )
    logged = _logged(svc, sid)
    assert SECRET not in logged and "[credential GITHUB_TOKEN]" in logged
    task.cancel()


# ------------------------------------------------------------------ the tool


def _tool(session_id: str, service: Any) -> RequestCredentialTool:
    runtime = SimpleNamespace(
        chat_service=lambda: service, cached_agent=lambda _id: SimpleNamespace(name="Ada")
    )
    return RequestCredentialTool(runtime, "ada", session_id=session_id)


_ARGS = {
    "env": "GITHUB_TOKEN",
    "label": "GitHub token",
    "description": "To push the fix. Create it under Settings > Developer settings.",
}


async def test_the_tool_asks_and_the_agent_only_learns_the_name(tmp_path: Path, vault) -> None:
    svc, sid, task = await _service_with_turn(tmp_path)
    q = svc.subscribe(sid)
    first = await asyncio.wait_for(_tool(sid, svc).execute(dict(_ARGS), None), timeout=1)
    assert first.success and first.output["status"] == "waiting"
    card = await _next(q, "credential_required")
    assert await svc.submit_credential(sid, card["request_id"], SECRET)
    result = await _tool(sid, svc).execute({"wait_for": card["request_id"]}, None)
    assert result.success and result.output["status"] == "saved"
    assert "$GITHUB_TOKEN" in result.output["note"] and "society_shell" in result.output["note"]
    assert SECRET not in json.dumps(result.output) + (result.error or "")
    assert vault.values("ada") == {"GITHUB_TOKEN": SECRET}
    assert [row.label for row in vault.list("ada")] == ["GitHub token"]
    again = await _tool(sid, svc).execute(dict(_ARGS), None)
    assert again.success and again.output["status"] == "available"  # no second card
    task.cancel()


async def test_checking_a_pending_field_returns_without_waiting(tmp_path: Path, vault) -> None:
    svc, sid, task = await _service_with_turn(tmp_path)
    tool = _tool(sid, svc)
    first = await asyncio.wait_for(tool.execute(dict(_ARGS), None), timeout=1)
    assert first.success and first.output["status"] == "waiting"
    rid = first.output["request_id"]
    pending = await asyncio.wait_for(tool.execute({"wait_for": rid}, None), timeout=1)
    assert pending.output["status"] == "waiting"
    assert svc.pending_credential_requests(sid) == [rid]
    assert await svc.decline_credential(sid, rid)
    second = await tool.execute({"wait_for": rid}, None)
    assert not second.success and second.output["status"] == "declined"
    assert "not set" in (second.error or "")
    gone = await tool.execute({"wait_for": "nope"}, None)
    assert not gone.success
    task.cancel()


async def test_followup_finishes_before_the_token_is_saved(
    tmp_path: Path, vault, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.agent_chat import service as service_module
    from dodaios.agent_chat.events import make_event
    from dodaios.agent_chat.send_queue import send_or_queue

    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Testo")
    session = svc.store.create_session(
        provider="fakeprov", model="m", effort="", cwd=str(tmp_path), session_id=SID,
        surface="society",
    )
    results = []
    replies = []

    async def bind(_sid, **_kwargs):
        return session

    async def run(handle, prompt):
        if not results:
            results.append(await _tool(SID, svc).execute(dict(_ARGS), None))
        else:
            replies.append(prompt)
            assert svc.pending_credential_requests(SID) == [results[0].output["request_id"]]
            await handle.emit(make_event("assistant_text", {
                "turn_id": handle.turn_id, "text": "It allows me to open the pull request.",
            }))
        await handle.emit(make_event("turn_finished", {
            "turn_id": handle.turn_id, "status": "done",
        }))

    async def local(_session_id):
        return "local"

    # A society turn reads the agent's execution environment before any runner starts.
    monkeypatch.setattr(service_module, "society_execution_environment", local)
    monkeypatch.setattr(svc, "bind_society_session", bind)
    monkeypatch.setattr(service_module, "resolve_runner", lambda *a, **k: "api")
    monkeypatch.setattr(service_module, "supports_api_runner", lambda _provider: True)
    monkeypatch.setattr(service_module, "run_api_turn", run)
    try:
        await svc.send(SID, "Open the pull request")
        await asyncio.wait_for(svc.wait_turn(SID), timeout=2)
        assert results[0].output["status"] == "waiting"
        rid = results[0].output["request_id"]
        turn_id, queue_id = await send_or_queue(svc, SID, "What do you need it for?")
        assert turn_id and not queue_id
        await asyncio.wait_for(svc.wait_turn(SID), timeout=2)
        assert replies == ["What do you need it for?"]
        assert not vault.has("ada", "GITHUB_TOKEN")
        assert await svc.submit_credential(SID, rid, SECRET)
        assert vault.values("ada") == {"GITHUB_TOKEN": SECRET}
        assert (await _tool(SID, svc).execute({"wait_for": rid}, None)).output["status"] == "saved"
        assert SECRET not in _logged(svc, SID)
    finally:
        await svc.cancel(SID)


async def test_routines_and_bad_requests_never_open_a_field(vault) -> None:
    opened: list[Any] = []
    service = SimpleNamespace(open_credential_request=lambda *a, **k: opened.append(a))
    routine = await _tool("society:ada:routine:t1:run1", service).execute(dict(_ARGS), None)
    assert not routine.success and routine.output["status"] == "unattended"
    bad = await _tool(SID, service).execute({**_ARGS, "env": "path"}, None)
    assert not bad.success and "invalid request" in (bad.error or "")
    nameless = await _tool(SID, service).execute({**_ARGS, "label": " "}, None)
    assert not nameless.success
    unexplained = await _tool(SID, service).execute({**_ARGS, "description": " "}, None)
    assert not unexplained.success and "explain why" in unexplained.error
    assert opened == []


def test_the_tool_is_offered_outside_routines(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.society import surface

    browser = SimpleNamespace(is_installed=lambda: False, live=SimpleNamespace(model_resolver=None))
    rt = SimpleNamespace(browser=browser, chat_service=lambda: None, cached_agent=lambda _: None)
    monkeypatch.setattr(surface, "current_runtime", lambda: rt)
    canonical = SimpleNamespace(session_id="society:ada", cwd="", permission_mode="")
    routine = SimpleNamespace(
        session_id="society:ada:routine:t1:run1", cwd="", permission_mode="bypass"
    )
    assert CREDENTIAL_TOOL_NAME in surface.society_tools(None, None, canonical)
    assert CREDENTIAL_TOOL_NAME not in surface.society_tools(None, None, routine)


# ------------------------------------------------------------------ where the value is used


class _EnvBackend:
    name = "local"
    accepts_env = True

    def __init__(self) -> None:
        self.extra_env: dict[str, str] | None = None

    async def run(self, command: str, *, cwd: Path, timeout_s: float, extra_env=None):
        self.extra_env = dict(extra_env or {})
        return ShellResult(output=f"Bearer {SECRET}", exit_code=0, seconds=0.01)


async def test_society_shell_sets_the_variable_and_masks_its_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.society.agent_tools import ShellTool
    from dodaios.society.runtime import SocietyRuntime

    rt = SocietyRuntime(tmp_path / "society", seed_starter_team=False)
    await rt.ensure_started()
    try:
        await rt.roster.create(name="Scout")
        store = CredentialVault(tmp_path / "creds", secrets=FakeSecretStore())
        store.store("scout", "GITHUB_TOKEN", SECRET)
        monkeypatch.setattr(credentials, "current_vault", lambda: store)
        backend = _EnvBackend()
        tool = ShellTool(rt, "scout", workspace=tmp_path / "ws", backend=backend)
        ctx = SimpleNamespace(trace_id=uuid4(), user_utterance="", config={}, memory_read=None)
        command = 'curl -H "Authorization: Bearer $GITHUB_TOKEN" https://api.github.com/user'
        result = await tool.execute({"command": command}, ctx)
        assert result.success, result.error
        assert backend.extra_env == {
            "GITHUB_TOKEN": SECRET, "JARVIS_CHAT_SESSION": "society:scout",
            "JARVIS_CLI_CALLER": "assistant",
        }
        assert result.output["output"] == "Bearer [credential GITHUB_TOKEN]"
    finally:
        await rt.close()


async def test_the_briefing_names_stored_credentials_and_says_when_there_are_none(
    tmp_path: Path, vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.society.surface import _credential_line

    monkeypatch.setattr(credentials, "vault_for", lambda _data_dir: vault)
    rt = SimpleNamespace(data_dir=tmp_path)
    # A resumed CLI conversation remembers a token it once saved; the briefing
    # must say it is gone, or the agent reports a deleted credential as stored.
    assert "Stored credentials: none" in await _credential_line(rt, "ada")
    vault.store("ada", "DISCORD_BOT_TOKEN", SECRET, label="Discord bot token")
    line = await _credential_line(rt, "ada")
    assert "DISCORD_BOT_TOKEN (Discord bot token)" in line and SECRET not in line


async def test_a_question_card_never_asks_for_the_secret_itself() -> None:
    from dodaios.society.ask_tool import AskUserTool

    rt = SimpleNamespace(chat_service=lambda: None)
    tool = AskUserTool(rt, "ada", session_id=SID)
    asking = {"question": "Please paste your Discord bot token.", "options": ["Done", "Later"]}
    result = await tool.execute({"questions": [asking]}, None)
    assert not result.success and "society_request_credential" in (result.error or "")
    # Choosing HOW to connect is a real decision, not a secret.
    choice = {"question": "Connect the bot with a token or a browser login?", "options": ["Token", "Browser"]}  # noqa: E501
    result = await tool.execute({"questions": [choice]}, None)
    assert "society_request_credential" not in (result.error or "")


# ------------------------------------------------------------------ masking


def _printed_forms(value: str) -> list[str]:
    import base64
    import html
    from urllib.parse import quote, quote_plus

    raw = value.encode()
    return [
        value, quote(value), quote(value, safe=""), quote(value, safe="").replace("%2F", "%2f"),
        quote_plus(value), html.escape(value), json.dumps(value)[1:-1],
        base64.encodebytes(raw).decode(),  # 76 columns, as ``base64`` prints it
        base64.urlsafe_b64encode(raw).decode().rstrip("="),
        base64.b64encode(b"me:" + raw + b"@host").decode(),  # inside a longer text
        json.dumps(value)[1:-1].replace("/", "\\/"),
        json.dumps(value)[1:-1].replace("&", "\\u0026").replace("<", "\\u003C"),
        "".join(c if c.isalnum() else f"&#{ord(c)};" for c in value),
        "".join(c if c.isalnum() else f"&#x{ord(c):X};" for c in value),
        "".join(c if c.isalnum() else f"\\{c}" for c in value),  # ``printf %q``
        "\n".join(value[i : i + 9] for i in range(0, len(value), 9)),  # a narrow terminal
    ]


@pytest.mark.parametrize(
    "value", ["github_pat_" + "aB3dE5fG7h" * 9, "wJalr/K7+bPxRfiCY", "c0rrect horse & <battery>"]
)
def test_a_value_is_masked_in_every_common_form(vault: CredentialVault, value: str) -> None:
    vault.store("ada", "TOK", value)
    for form in _printed_forms(value):
        masked = vault.redact("ada", f"out {form} end")
        assert "[credential TOK]" in masked and form not in masked, form


def test_a_long_run_of_white_space_does_not_stop_the_masking(vault: CredentialVault) -> None:
    import time

    vault.store_login("ada", "shop", "a@b.example", "  pass    phrase  ", url="reddit.com")
    started = time.process_time()
    masked = vault.redact("ada", " " * 30_000 + "pass" + " " * 30_000 + "pass    phrase")
    assert masked.endswith("[credential shop password]")
    assert time.process_time() - started < 5


def test_a_replaced_or_deleted_value_stays_masked(vault: CredentialVault) -> None:
    """A command that started before may still print it."""
    vault.store("ada", "TOK", SECRET)
    vault.shell_env("ada")
    vault.store("ada", "TOK", "new-value-123456")
    vault.delete("ada", "TOK")
    assert vault.redact("ada", f"{SECRET} new-value-123456") == "[credential TOK] new-value-123456"


@pytest.mark.parametrize("fault", ["damaged index", "locked store"])
async def test_an_unreadable_vault_withholds_the_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    from dodaios.agent_chat.service import _redact_credentials

    secrets = FakeSecretStore()
    CredentialVault(tmp_path, secrets=secrets).store("ada", "TOK", SECRET)
    vault = CredentialVault(tmp_path, secrets=secrets)  # the app restarted
    monkeypatch.setattr(credentials, "current_vault", lambda: vault)
    index = vault._index_path("ada")  # noqa: SLF001
    whole = index.read_text(encoding="utf-8")
    if fault == "damaged index":
        index.write_text(whole[:20], encoding="utf-8")
    else:
        secrets.locked = True
    event = {
        "kind": "tool_result",
        "payload": {"call_id": "c", "status": "done", "output": f"out {SECRET}"},
    }
    monkeypatch.setattr(credentials, "_RETRY_S", 0.0)
    hidden = await _redact_credentials(SID, event)
    assert SECRET not in json.dumps(hidden)
    assert hidden["payload"]["call_id"] == "c" and hidden["payload"]["status"] == "done"
    # The chat says what to do about it, and the person's own words stay.
    assert "vault" in hidden["payload"]["output"]
    assert "TOK" in hidden["payload"]["output"] or fault == "damaged index"
    own = {"kind": "user_message", "payload": {"text": "hello"}}
    assert await _redact_credentials(SID, own) == own
    # Readable again: masked as usual, without a restart.
    index.write_text(whole, encoding="utf-8")
    secrets.locked = False
    masked = await _redact_credentials(SID, event)
    assert masked["payload"]["output"] == "out [credential TOK]"


async def test_one_lost_value_hides_neither_the_chat_nor_the_other_values(tmp_path: Path) -> None:
    """A data folder on a new computer: the list names a value its store never had."""
    secrets = FakeSecretStore()
    vault = CredentialVault(tmp_path, secrets=secrets)
    vault.store("ada", "TOK", SECRET)
    vault.store("ada", "LOST", "lost-value-123456")
    vault.store_login("ada", "reddit", "a@b.example", "a long password", url="reddit.com")
    del secrets.values[vault._slot("ada", "LOST")]  # noqa: SLF001
    for locked_later in (False, True):
        fresh = CredentialVault(tmp_path, secrets=secrets)
        assert fresh.redact("ada", f"it says {SECRET}") == "it says [credential TOK]"
        assert fresh.has_login("ada", "reddit") and fresh.browser_secrets("ada")
        assert fresh.has("ada", "TOK") and not fresh.has("ada", "LOST")
        secrets.locked = locked_later
    # The only one there is: still nothing to hide, and it can be deleted.
    vault.delete("ada", "TOK")
    vault.delete_login("ada", "reddit")
    secrets.locked = False
    fresh = CredentialVault(tmp_path, secrets=secrets)
    assert fresh.redact("ada", "hello") == "hello"
    assert fresh.delete("ada", "LOST") and fresh.list("ada") == []


def test_a_store_that_locks_between_two_reads_keeps_its_masks(tmp_path: Path, monkeypatch) -> None:
    secrets = FakeSecretStore()
    vault = CredentialVault(tmp_path, secrets=secrets)
    vault.store("ada", "TOK", SECRET)
    vault.store("ada", "LATER", "later-value-123456")
    fresh, slot = CredentialVault(tmp_path, secrets=secrets), vault._slot("ada", "LATER")  # noqa: SLF001
    kept = secrets.values.pop(slot)
    monkeypatch.setattr(
        secrets, "refuses", lambda _slots: secrets.locked or slot not in secrets.values
    )
    monkeypatch.setattr(credentials, "_RETRY_S", 0.0)
    text = f"{SECRET} later-value-123456"
    assert fresh.redact("ada", text) == "[credential TOK] later-value-123456"
    secrets.locked = True
    assert fresh.redact("ada", text) == "[credential TOK] later-value-123456"
    secrets.locked = False
    secrets.values[slot] = kept  # unlocked: found without a restart
    assert fresh.redact("ada", text) == "[credential TOK] [credential LATER]"


async def test_a_failed_read_of_the_chat_withholds_its_text(vault, tmp_path: Path) -> None:
    import sqlite3

    from dodaios.agent_chat.events import make_event
    from dodaios.society.roster import LEAD_AGENT_ID

    vault.store(LEAD_AGENT_ID, "TOK", SECRET)
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "T")
    svc.store.create_session(
        provider="p", model="m", effort="", cwd=str(tmp_path), session_id="lead", surface="jarvis"
    )
    real, failed = svc.store.get_session, []

    def once_locked(session_id: str):
        if not failed:
            failed.append(True)
            raise sqlite3.OperationalError("database is locked")
        return real(session_id)

    svc.store.get_session = once_locked  # type: ignore[method-assign]
    await svc._emit("lead", make_event("tool_result", {"call_id": "c", "output": SECRET}))
    assert failed and SECRET not in json.dumps(svc.store.list_events("lead"))


async def test_streamed_text_is_masked_across_its_pieces(vault, tmp_path: Path) -> None:
    from dodaios.agent_chat.events import make_event

    vault.store("ada", "TOK", SECRET)
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "T")
    svc.store.create_session(
        provider="p", model="m", effort="", cwd=str(tmp_path), session_id=SID, surface="society"
    )
    queue, text = svc.subscribe(SID), f"the token is {SECRET} as asked"
    for start in range(0, len(text), 4):
        piece = {"turn_id": "t", "message_id": "m", "text": text[start : start + 4]}
        await svc._emit(SID, make_event("text_delta", piece))
    shown = "".join(queue.get_nowait()["payload"]["text"] for _ in range(queue.qsize()))
    assert shown == "the token is [credential TOK] as asked"


@pytest.mark.parametrize("before", [14_990, 15_010 + 500])
async def test_a_shortened_output_shows_no_part_of_a_value(
    vault, tmp_path: Path, before: int
) -> None:
    from dodaios.society.agent_tools import ShellTool
    from dodaios.society.runtime import SocietyRuntime
    from dodaios.society.shell import LocalBackend

    rt = SocietyRuntime(tmp_path / "society", seed_starter_team=False)
    await rt.ensure_started()
    try:
        await rt.roster.create(name="Scout")
        vault.store("scout", "TOK", SECRET)
        (tmp_path / "ws").mkdir()
        (tmp_path / "ws" / "p.py").write_text(
            f"import os\nprint('0' * {before} + os.environ['TOK'] + '0' * (30_500 - {before}))\n",
            encoding="utf-8",
        )
        tool = ShellTool(rt, "scout", workspace=tmp_path / "ws", backend=LocalBackend())
        ctx = SimpleNamespace(trace_id=uuid4(), user_utterance="", config={}, memory_read=None)
        output = (await tool.execute({"command": "python p.py"}, ctx)).output["output"]
    finally:
        await rt.close()
    assert "characters cut" in output and "s3cr3t" not in output


@pytest.mark.parametrize(
    "question",
    [
        "What\u2019s your GitHub password?",
        "I need your Discord bot token. Please paste it here.",
        "Tell me your pass\u200bword.",
        "Bitte trage dein Passwort ein.",  # i18n-allow
        "Dime tu contrase\u00f1a.",  # i18n-allow
        "Qual \u00e9 a sua senha?",  # i18n-allow
        "\u4f60\u7684\u5bc6\u7801\u662f\u4ec0\u4e48\uff1f",  # i18n-allow
    ],
)
async def test_a_question_for_a_secret_gets_no_card_however_it_is_worded(question: str) -> None:
    from dodaios.society.ask_tool import AskUserTool

    tool = AskUserTool(SimpleNamespace(chat_service=lambda: None), "ada", session_id=SID)
    result = await tool.execute({"questions": [{"question": question, "kind": "text"}]}, None)
    assert "society_request_credential" in (result.error or "")


async def test_a_question_about_secrets_still_gets_its_card() -> None:
    from dodaios.society.ask_tool import AskUserTool

    tool = AskUserTool(SimpleNamespace(chat_service=lambda: None), "ada", session_id=SID)
    field = {"label": "Access token", "description": "I open a secure field for it."}
    for question in (
        {"question": "How many tokens may one run cost?", "kind": "text"},
        {"question": "Where do you keep your API keys?", "kind": "text"},
        {"question": "How should I connect to GitHub?", "options": [field, "Browser login"]},
        {"question": "Should passwords expire?", "options": ["Yes", "No"]},
    ):
        result = await tool.execute({"questions": [question]}, None)
        assert "society_request_credential" not in (result.error or ""), question
    # An answer that asks for the value is the same request.
    paste = {"label": "Paste token", "description": "Paste your bot token below as the answer"}
    asked = {"question": "How should I connect to Discord?", "options": [paste, "Skip"]}
    result = await tool.execute({"questions": [asked]}, None)
    assert "society_request_credential" in (result.error or "")
