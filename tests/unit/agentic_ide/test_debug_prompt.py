"""What a coding agent receives for a paused debug session."""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.agentic_ide.debugging import prompt
from dodaios.agentic_ide.debugging.model import Breakpoint, DebugError, Launch
from tests.fakes.fake_debug_session import FakeDebugSession

SOURCE = """\
def matches(post, query):
    normalized = query.lower()
    return post.location.lower()

matches(None, 'Japan')
"""


@pytest.fixture
def session(tmp_path: Path) -> FakeDebugSession:
    program = tmp_path / "blog.py"
    program.write_text(SOURCE, encoding="utf-8")
    made = FakeDebugSession(
        session_id="s1",
        workspace_id="w",
        root=tmp_path,
        launch=Launch(program=str(program), cwd=tmp_path, label="blog.py"),
        breakpoints=[Breakpoint(str(program), 2, condition="query")],
        on_change=lambda: None,
    )
    made.start()
    return made


def test_the_whole_session_names_the_error_the_stack_and_the_values(session) -> None:
    built = prompt.build_context(session, {"kind": "session"})
    text = built["text"]

    assert built["label"] == {"program": "blog.py", "kind": "session", "reason": "exception"}
    assert text.startswith(prompt.HEADER)
    assert "Program: blog.py (Python 3.12.0), paused on an exception that nothing caught." in text
    assert "Exception: AttributeError: 'NoneType' object has no attribute 'lower'" in text
    assert "1. matches - blog.py:3" in text
    assert "2. <module> - blog.py:5" in text
    # The paused line is marked in its surrounding source.
    assert ">     3 |     return post.location.lower()" in text
    # The innermost frame's object is opened one level: the cause is in there.
    assert "- post: Post = <Post object>\n  - title: str = 'Packing light'" in text
    assert "  - location: NoneType = None" in text
    assert "- blog.py:2 when query" in text
    assert "Program output (last lines):\n  started" in text


def test_a_value_named_like_a_credential_never_reaches_the_agent(session) -> None:
    text = prompt.build_context(session, {"kind": "session"})["text"]
    assert "sk-do-not-send" not in text
    assert f"- api_key: str = {prompt.HIDDEN}" in text
    # Functions are counted, not listed: they are rarely what a bug is about.
    assert "helper" not in text
    assert "(not listed: 1 functions, classes and modules)" in text


@pytest.mark.parametrize("name", ["API_KEY", "authToken", "db_password", "client_secret", "Cookie"])
def test_credential_names_are_recognised(name: str) -> None:
    assert prompt.looks_like_credential(name)


@pytest.mark.parametrize("name", ["query", "posts", "keyboard", "author"])
def test_ordinary_names_are_not_hidden(name: str) -> None:
    assert not prompt.looks_like_credential(name)


def test_one_scope_one_variable_and_an_expression_can_be_attached_alone(session) -> None:
    scope = prompt.build_context(session, {"kind": "scope", "frame": 1, "scope": 0})
    assert scope["label"]["name"] == "<module>"
    assert scope["label"]["scope"] == "module"
    assert "Module variables:\n- posts: list = [<Post object>]" in scope["text"]
    assert "query" not in scope["text"].split("Module variables:")[1]

    variable = prompt.build_context(
        session, {"kind": "variable", "frame": 0, "scope": 0, "name": "post"}
    )
    assert variable["label"]["name"] == "post"
    assert variable["text"].endswith(
        "Variable:\n- post: Post = <Post object>\n"
        "  - title: str = 'Packing light'\n  - location: NoneType = None"
    )

    expression = prompt.build_context(
        session, {"kind": "expression", "frame": 0, "expression": "len(posts)"}
    )
    assert expression["text"].endswith("Expression:\n- len(posts): int = 42")


def test_what_is_gone_is_refused_with_a_reason(session) -> None:
    for selection in (
        {"kind": "variable", "frame": 0, "scope": 0, "name": "gone"},
        {"kind": "scope", "frame": 7, "scope": 0},
        {"kind": "scope", "frame": 0, "scope": 4},
        {"kind": "expression", "frame": 0, "expression": "  "},
    ):
        with pytest.raises(DebugError) as refused:
            prompt.build_context(session, selection)
        assert refused.value.code == "bad_request"
    with pytest.raises(DebugError, match="NameError"):
        prompt.build_context(session, {"kind": "expression", "frame": 0, "expression": "boom"})

    session.resume("continue")
    with pytest.raises(DebugError) as refused:
        prompt.build_context(session, {"kind": "session"})
    assert refused.value.code == "not_paused"


def test_a_very_long_snapshot_is_cut(session, monkeypatch) -> None:
    monkeypatch.setattr(prompt, "MAX_TEXT_CHARS", 200)
    text = prompt.build_context(session, {"kind": "session"})["text"]
    assert len(text) < 300
    assert text.endswith("(the rest was cut to keep the message short)")
