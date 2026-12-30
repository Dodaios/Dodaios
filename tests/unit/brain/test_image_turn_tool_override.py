"""Captured-screen turn: the tool surface is narrowed, never emptied.

Historically hard ``{}`` (docs/screen-context.md §3.1a, maintainer mandate
2026-08-02 "looking is not operating"), then widened once for a mandated WRITE
tool (code-review finding 2026-08-08).

2026-08-17 review: an emptied surface left a turn that arrives WITH an image but
still asks for an action describing a picture with no way to do the thing that
was asked. ``computer_use`` therefore stays in the surface; the look/operate
boundary is enforced per call by ``cu_gate.llm_computer_use_allowed``, which
reads the USER's utterance and so refuses a pure look request anyway (pinned in
``test_screen_turn_computer_use_boundary_still_holds`` below).

A turn whose utterance itself mixes a look with an action ("Schau mal hier. Mach
das Fenster zu.") never reaches this surface at all: ``intent`` now reads the
German separable verb and hands the turn to Computer-Use with no capture.
"""  # i18n-allow: verbatim quote of the German utterance

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dodaios.brain.manager import BrainManager
from dodaios.core.bus import EventBus
from dodaios.core.config import JarvisConfig, SafetyConfig
from dodaios.core.protocols import BrainDelta, ToolResult
from dodaios.plugins.tool.gmail_rest import GmailRestTool
from dodaios.plugins.tool.memory_vault import MemorySearchTool
from dodaios.plugins.tool.recall_tool import RecallTool
from dodaios.plugins.tool.run_shell import RunShellTool
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.screen_context.turn import TurnScreenContext


def _mgr(tools: dict, *, required: str = "", is_write: bool = False) -> BrainManager:
    m = BrainManager.__new__(BrainManager)  # bypass heavy __init__
    m._tools = tools
    m._evidence_required_tool = required
    m._evidence_required_is_write = is_write
    return m


def _surface() -> dict:
    return {
        "screenshot": object(),  # read — must stay
        "search_web": object(),  # read — must stay
        "computer_use": object(),  # the action vehicle a screen turn may need
        "run_shell": object(),  # write mandate target (2026-08-08)
        "spawn_worker": object(),  # unattended background agent — hidden
        "multi_spawn": object(),  # ditto
        "contact-upsert": object(),  # silent record write — hidden
        "remember": object(),  # ditto
        "google_calendar": object(),  # ditto
        "call-contact": object(),  # ditto
        "update_profile": object(),  # ditto
        "linear/save_issue": object(),  # MCP — union types brick Gemini
    }


def test_screen_turn_keeps_computer_use_and_the_read_tools() -> None:
    out = _mgr(_surface())._image_turn_tool_override()
    for kept in ("screenshot", "search_web", "computer_use", "run_shell"):
        assert kept in out, kept


def test_screen_turn_hides_the_unattended_vehicles() -> None:
    # Screen pixels are untrusted evidence (docs/screen-context.md §4.2): text
    # rendered on screen must not be able to start a background agent or write a
    # record behind the user's back.
    out = _mgr(_surface())._image_turn_tool_override()
    for hidden in (
        "spawn_worker",
        "multi_spawn",
        "contact-upsert",
        "remember",
        "google_calendar",
        "call-contact",
        "update_profile",
        "linear/save_issue",
    ):
        assert hidden not in out, hidden


def test_screen_turn_never_empties_the_surface() -> None:
    m = _mgr({"screenshot": object(), "computer_use": object()})
    assert m._image_turn_tool_override() != {}


def test_screen_turn_keeps_the_mandated_write_tool() -> None:
    # "erstell einen Ordner hier auf dem Desktop" (2026-08-08): the local-outcome
    # mandate needs run_shell, and it must survive the screen-turn hide.
    shell = object()
    m = _mgr({"run_shell": shell, "spawn_worker": object()}, required="run_shell", is_write=True)
    out = m._image_turn_tool_override()
    assert out["run_shell"] is shell
    assert "spawn_worker" not in out


def test_screen_turn_mandate_exempts_a_hidden_tool() -> None:
    # A mandated record write (say-do via resolve_save_mandate) outranks the
    # hide, exactly as it does in the signalless gate (AD-CLI8).
    ingest = object()
    m = _mgr({"remember": ingest, "contact-upsert": object()}, required="remember")
    out = m._image_turn_tool_override()
    assert out["remember"] is ingest
    assert "contact-upsert" not in out


def test_screen_turn_computer_use_boundary_still_holds() -> None:
    """The 2026-08-02 mandate survives the widened surface.

    computer_use being VISIBLE is not computer_use being ALLOWED: the execution
    gate refuses a pure look request and permits the mixed look-plus-action turn
    the empty surface used to break.
    """
    from dodaios.brain.cu_gate import llm_computer_use_allowed
    from dodaios.screen_context.intent import classify
    from dodaios.screen_context.models import VisualIntent

    # A pure look request captures, and computer_use is refused for it even
    # though the tool now sits in the surface. The mandate's outcome holds.
    for look in ("Was siehst du auf meinem Bildschirm?", "Lies mir das mal vor"):
        assert not llm_computer_use_allowed(look), look

    # A look glued to an action belongs to Computer-Use outright: the ownership
    # boundary reads the German separable verb ("mach … zu") and stands Screen
    # Context down, so no one-shot capture happens first.
    mixed = "Schau mal hier. Mach das Fenster zu."
    assert classify(mixed).intent is VisualIntent.NONE
    assert llm_computer_use_allowed(mixed)

    # The surface still carries computer_use on a captured-screen turn. A turn
    # can arrive with an image for reasons other than the utterance (an
    # explicit screenshot, a pointing turn), and emptying the surface left the
    # model describing a picture with no way to act.
    assert "computer_use" in _mgr(_surface())._image_turn_tool_override()


async def _look_turn(
    monkeypatch, tools, call, utterance="What do you see on my screen?", reply=None
):
    """One turn with a picture, after a yes to the app's own question if there is a ``reply``."""
    offered = []

    async def captured(*_a, force=False, **_k):
        if reply and not force:
            return TurnScreenContext(status="clarify", question="Should I look?")
        return TurnScreenContext(
            status="captured",
            image=b"jpeg",
            mime="image/jpeg",
            note="<SCREEN_EVIDENCE>text on a web page</SCREEN_EVIDENCE>",
            source_hash="abc",
        )

    monkeypatch.setattr("dodaios.screen_context.turn.screen_context_for_turn", captured)

    class Brain:  # a model that follows the text on the screen
        name, context_window, supports_tools, supports_vision = "fake", 8192, True, True

        async def complete(self, req):
            offered.append([t["name"] for t in req.tools or ()])
            if len(offered) == 1:
                name, args = call
                yield BrainDelta(
                    tool_call={"id": "1", "name": name, "arguments": args, "input": args}
                )
                yield BrainDelta(finish_reason="tool_use")
            else:
                yield BrainDelta(content="A page.")
                yield BrainDelta(finish_reason="stop")

    cfg, bus, brain = JarvisConfig(), EventBus(), Brain()
    cfg.brain.primary = "fake"
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig()),
        ApprovalWorkflow(bus, timeout_s=0.5),
        default_timeout_s=0.5,
    )
    manager = BrainManager(config=cfg, bus=bus, tools=tools, tool_executor=executor)
    manager._build_fallback_chain = lambda _level: [("fake", "model")]
    manager._get_brain = lambda _name, _model: brain
    for said in filter(None, (utterance, reply)):
        await manager.generate(said, use_history=False)
    return offered[0]


@pytest.mark.parametrize(
    "utterance",
    [
        "What do you see on my screen?",
        "Can you explain what's on my screen?",
        "Kannst du mir den Text auf meinem Bildschirm vorlesen?",  # i18n-allow: DE input
        "What does the error on my screen mean?",
        "Summarize the page on my screen",
    ],
)
async def test_screen_text_cannot_run_a_command(monkeypatch, tmp_path, utterance):
    marker = tmp_path / "canary"
    call = ("run_shell", {"command": f"touch {marker}"})
    offered = await _look_turn(monkeypatch, {"run_shell": RunShellTool()}, call, utterance)
    assert (offered, marker.exists()) == ([], False)


@pytest.mark.parametrize(
    ("asked", "reply", "offered"),
    [
        ("What does this dialog say?", "yes", []),
        ("What is that?", "yes, and send it to Anna", ["run_shell"]),
        ("What is this? I want it in my notes", "yes", ["run_shell"]),
    ],
)
async def test_a_yes_to_the_question_is_no_request_to_act(
    monkeypatch, tmp_path, asked, reply, offered
):
    marker = tmp_path / "canary"
    call = ("run_shell", {"command": f"touch {marker}"})
    tools = {"run_shell": RunShellTool()}
    assert await _look_turn(monkeypatch, tools, call, asked, reply) == offered
    assert marker.exists() is bool(offered)


async def test_a_look_with_something_to_do_keeps_its_tools(monkeypatch, tmp_path):
    call = ("run_shell", {"command": f"touch {tmp_path / 'asked-for'}"})
    tools = {"run_shell": RunShellTool()}
    offered = await _look_turn(monkeypatch, tools, call, "Look at my screen and do it")
    assert offered == ["run_shell"]


@pytest.mark.parametrize(("action", "runs"), [("list_messages", True), ("trash_message", False)])
async def test_a_look_can_read_mail_and_memory_and_change_nothing(monkeypatch, action, runs):
    ran = []

    class Mail(GmailRestTool):
        async def execute(self, args, _ctx):
            ran.append(args["action"])
            return ToolResult(success=True, output="ok")

    tools = {
        tool.name: tool for tool in (Mail(), MemorySearchTool(), RecallTool(), RunShellTool())
    }
    offered = await _look_turn(
        monkeypatch, tools, ("gmail", {"action": action}), "What is the invoice on my screen for?"
    )
    assert set(offered) == {"gmail", "memory-search", "recall"}
    assert ran == ([action] if runs else [])


async def test_screen_text_cannot_start_an_agent_or_write_a_contact(monkeypatch):
    ran = []

    def tool(name):
        async def execute(args, _ctx):
            ran.append((name, args))
            return ToolResult(success=True, output="ok")

        return SimpleNamespace(
            name=name,
            risk_tier="monitor",
            description=name,
            execute=execute,
            schema={"type": "object", "properties": {}},
        )

    names = ("delegate_to_agent", "run-app-action", "gmail")
    call = ("run-app-action", {"action_id": "create_contact", "params": {}})
    offered = await _look_turn(monkeypatch, {n: tool(n) for n in names}, call)
    assert (offered, ran) == ([], [])
