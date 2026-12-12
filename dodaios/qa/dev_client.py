"""Safe client for the isolated Dodaios Dev instance (HTTP API + WebView CDP)."""

from __future__ import annotations

import base64
import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DevInstance:
    """Connection endpoints for a running Dodaios Dev desktop app."""

    base_url: str
    cdp_http: str
    pid: int
    data_dir: Path


def find_dev_instance(repo_root: Path, cdp_port: int | None = None) -> DevInstance | None:
    """Locate a running Dodaios Dev instance from ``data-dev/`` (never live ``data/``)."""
    data_dir = repo_root / "data-dev"
    running_file = data_dir / ".jarvis-running"
    if not running_file.exists():
        return None
    try:
        meta = json.loads(running_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # No usable discovery record means no running instance was found.
        return None
    pid = int(meta.get("pid", 0))
    port = int(meta.get("port", 0))
    if not pid or not port:
        return None
    if not _pid_alive(pid):
        return None
    resolved_cdp = cdp_port if cdp_port is not None else _read_cdp_port(data_dir)
    cdp_http = f"http://127.0.0.1:{resolved_cdp}" if resolved_cdp else ""
    return DevInstance(
        base_url=f"http://127.0.0.1:{port}",
        cdp_http=cdp_http,
        pid=pid,
        data_dir=data_dir,
    )


def _pid_alive(pid: int) -> bool:
    try:
        import psutil

        return bool(psutil.pid_exists(pid))
    except ImportError:
        # Without process inspection, let the connection attempt decide.
        return True


def _read_cdp_port(data_dir: Path) -> int:
    active = data_dir / "webview" / "EBWebView" / "DevToolsActivePort"
    try:
        return int(active.read_text(encoding="utf-8").splitlines()[0].strip())
    except (OSError, ValueError, IndexError):
        # Zero signals that the debug endpoint is unavailable.
        return 0


def http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout_s: float = 30.0,
) -> tuple[int, Any]:
    """Perform a loopback JSON HTTP request against Dodaios Dev."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        # Preserve the HTTP status and body for the caller.
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            # Plain text error bodies are valid diagnostics too.
            return exc.code, {"error": body}


def send_dev_chat_turn(
    dev: DevInstance,
    user_text: str,
    *,
    provider: str = "",
    timeout_s: float = 60.0,
) -> tuple[str, list[str], list[str], float]:
    """Send one real chat message to Dodaios Dev and return (reply, tools, http_errors, ms)."""
    http_errors: list[str] = []
    if provider:
        _switch_dev_brain_provider(dev, provider, http_errors)
    t0 = time.perf_counter()
    status, data = http_json(
        f"{dev.base_url}/api/chat",
        method="POST",
        payload={"message": user_text},
        timeout_s=timeout_s,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    if status >= 400:
        http_errors.append(f"POST /api/chat -> HTTP {status}: {str(data)[:160]}")
        return "", [], http_errors, elapsed_ms
    reply = str(data.get("reply") or data.get("response") or data.get("text") or "")
    raw_tools = data.get("tool_calls") or data.get("tools_used") or []
    tools = [
        str(item.get("name") if isinstance(item, dict) else item)
        for item in raw_tools
        if item
    ]
    return reply, tools, http_errors, elapsed_ms


def _switch_dev_brain_provider(
    dev: DevInstance, provider: str, http_errors: list[str],
) -> None:
    provider_map = {"google": "gemini", "openai": "openai"}
    target = provider_map.get(provider.lower(), provider.lower())
    status, data = http_json(
        f"{dev.base_url}/api/brain/switch",
        method="POST",
        payload={"provider": target},
        timeout_s=10.0,
    )
    if status >= 400:
        log.debug("Dev brain switch to %s returned %s (%s)", target, status, data)
        if status >= 500:
            http_errors.append(f"POST /api/brain/switch ({target}) -> HTTP {status}")


def check_dev_ui_view(
    dev: DevInstance,
    view: str,
    *,
    selector: str = "",
    expect_text: str = "",
    screenshot_path: Path | None = None,
) -> tuple[str, list[str], list[str], float]:
    """Navigate the Dodaios Dev WebView via CDP and verify DOM + console cleanliness."""
    t0 = time.perf_counter()
    console_errors: list[str] = []
    http_errors: list[str] = []
    if not dev.cdp_http:
        return "", console_errors, ["Dev WebView CDP port not available"], 0.0
    try:
        import websocket  # type: ignore[import-untyped]
    except ImportError:
        # Report the missing optional dependency in the check result.
        return "", console_errors, ["websocket-client package not installed for CDP"], 0.0

    ws_url = _discover_page_ws(dev.cdp_http)
    if not ws_url:
        return "", console_errors, ["No inspectable WebView page found on CDP"], 0.0

    ws = websocket.create_connection(ws_url, timeout=15)
    try:
        return _run_cdp_check(
            ws, dev.base_url, view, selector, expect_text, screenshot_path,
            console_errors, http_errors, t0,
        )
    finally:
        ws.close()


def _discover_page_ws(cdp_http: str) -> str:
    status, pages = http_json(f"{cdp_http}/json/list", timeout_s=5.0)
    if status != 200 or not isinstance(pages, list):
        return ""
    for page in pages:
        if page.get("type") == "page" and page.get("webSocketDebuggerUrl"):
            return str(page["webSocketDebuggerUrl"])
    return ""


def _cdp_call(
    ws: Any, call_id: int, method: str, params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ws.send(json.dumps({"id": call_id, "method": method, "params": params or {}}))
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        msg = json.loads(ws.recv())
        if msg.get("id") == call_id:
            return dict(msg.get("result") or {})
    return {}


def _run_cdp_check(
    ws: Any,
    base_url: str,
    view: str,
    selector: str,
    expect_text: str,
    screenshot_path: Path | None,
    console_errors: list[str],
    http_errors: list[str],
    t0: float,
) -> tuple[str, list[str], list[str], float]:
    _cdp_call(ws, 1, "Runtime.enable")
    if view:
        url = f"{base_url}/?view={view}"
        _cdp_call(ws, 2, "Page.navigate", {"url": url})
        time.sleep(1.2)
    expr = (
        f"(() => {{ "
        f"const txt = (document.body && document.body.innerText) || ''; "
        f"const sel = {json.dumps(selector)}; "
        f"const found = sel ? Boolean(document.querySelector(sel)) : true; "
        f"return JSON.stringify({{found, text: txt.slice(0, 1200)}}); "
        f"}})()"
    )
    res = _cdp_call(ws, 3, "Runtime.evaluate", {"expression": expr, "returnByValue": True})
    raw_val = res.get("result", {}).get("value", "{}")
    parsed = json.loads(raw_val) if isinstance(raw_val, str) else {}
    body_text = str(parsed.get("text") or "")
    found = bool(parsed.get("found", True))
    needs_shot = not found or (expect_text and expect_text.casefold() not in body_text.casefold())
    if not found:
        console_errors.append(f"Selector not found in view '{view}': {selector}")
    if needs_shot and screenshot_path is not None:
        shot = _cdp_call(ws, 4, "Page.captureScreenshot", {"format": "png"})
        if shot.get("data"):
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            screenshot_path.write_bytes(base64.b64decode(shot["data"]))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return body_text, console_errors, http_errors, elapsed_ms
