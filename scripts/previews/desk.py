"""The person's own running app: which coding thread opened a PR, and showing that thread.

Only routes the app already serves to a loopback caller. Nothing here starts an app.
"""

from __future__ import annotations

import json
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import quote

from scripts.previews.runtime import HOST


def call(repo: Path, method: str, path: str, body: dict | None = None) -> dict:
    from scripts.dev_preview import _read_meta

    port = _read_meta(repo / "data").get("port")
    if not isinstance(port, int) or not 0 < port < 65536:
        raise ValueError("noapp")
    # The app wants its own origin on a write, as its own launcher sends it.
    headers = {"Origin": f"http://{HOST}:{port}", "Content-Type": "application/json"}
    conn = HTTPConnection(HOST, port, timeout=30)
    try:
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        answer = conn.getresponse()
        data = json.loads(answer.read() or b"{}")
    except (OSError, HTTPException, json.JSONDecodeError) as exc:
        raise ValueError("noapp") from exc
    finally:
        conn.close()
    if answer.status != 200 or not isinstance(data, dict):
        raise ValueError("noapp")
    return data


def agents(repo: Path, slug: str, number: int) -> list[dict]:
    """The coding threads the app has on record for this PR, for every runner."""
    path = "/api/agentic-ide/git/github/review/detail"
    found = call(repo, "GET", f"{path}?repo={quote(slug, safe='')}&number={int(number)}")
    return [
        {field: str(agent.get(field) or "")[:200] for field in ("thread", "title", "name", "model")}
        for agent in found.get("agents") or []
        if isinstance(agent, dict) and agent.get("thread")
    ]


def show(repo: Path, thread: str) -> None:
    """Open the thread in the main window and bring the window forward."""
    params = dict(section="agentic-ide", target="thread", target_id=thread)
    done = call(repo, "POST", "/api/v1/invoke", dict(action="ui.navigate", params=params))
    if not done.get("ok"):
        raise ValueError("noapp")
    call(repo, "POST", "/api/window/focus")
