"""Nothing the app types into a pane carries a control character."""

from __future__ import annotations

import unicodedata

import httpx
import pytest
from fastapi import FastAPI

from dodaios.agentic_ide import session as session_mod
from dodaios.ui.web import agentic_ide_routes as routes
from tests.fakes.fake_pty_manager import FakePtyManager


def controls(text, keep=""):
    return [c for c in text if unicodedata.category(c) == "Cc" and c not in keep]


@pytest.mark.parametrize("multi_line", [False, True])
def test_the_filter_drops_delete_and_eight_bit_controls(multi_line):
    raw = "Gr\u00fc\u00dfe" + "\x7f" * 5 + "ok\x9b201~\x85end"
    clean = session_mod.sanitize_prompt(raw, keep_newlines=multi_line, strict=True)
    assert controls(clean, keep="\n") == []
    assert clean.startswith("Gr\u00fc\u00dfe")


async def _nothing(_value):
    return None


@pytest.mark.parametrize(
    ("file_name", "note"),
    [("a\x03b.txt", ""), ("a\x1b[201~b.txt", ""), ("plain.txt", "first\nsecond\x03")],
)
async def test_a_dropped_file_types_no_control_character(tmp_path, monkeypatch, file_name, note):
    fake = FakePtyManager()
    registry = session_mod.Registry(pty_manager=fake)
    monkeypatch.setattr(session_mod, "agent_argv", lambda name: (f"/usr/bin/{name}",))
    monkeypatch.setattr(session_mod, "get_registry", lambda: registry)
    monkeypatch.setattr(routes, "get_registry", lambda: registry)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    try:
        (workspace / file_name).write_text("x", encoding="utf-8")
    except OSError:
        pytest.skip("this file system refuses the name")
    await registry.start(str(workspace), [{"agent": "claude"}])
    await registry.attach("T1", 80, 24, _nothing, _nothing)
    app = FastAPI()
    app.include_router(routes.router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/agentic-ide/terminals/T1/attach",
            data={"paths": str(workspace / file_name), "note": note},
        )
    typed = "".join(data for _pty, data in fake.writes)
    assert controls(typed) == []
