"""Live check: a Hermes / OpenClaw agent through Jarvis' model gateway.

Starts the gateway (``dodaios.ui.web.runtime_gateway_routes``) behind the
real ``SurfaceSecurity`` guard on a free loopback port, builds the agent's
route exactly as a chat turn does (``model_map.route_for``), and runs two
turns of a real runtime through Jarvis' own driver against it. The model
calls go to the named Jarvis provider through Jarvis' own plugin (or, for
``openai-codex``, the ChatGPT subscription); the runtime only ever sees the
gateway token. Two model calls per run (a runtime may retry); all runtime
state lands in a temporary folder.

    python scripts/spikes/agent_runtimes_gateway_e2e.py hermes ollama qwen3.5:9b
    python scripts/spikes/agent_runtimes_gateway_e2e.py openclaw openai-codex
    python scripts/spikes/agent_runtimes_gateway_e2e.py hermes openai-codex --replay

``--replay`` uses a scripted provider: ``openai-codex`` checks Responses and
``ollama`` checks Chat Completions (no network to a model, no allowance used).
Failed runs retain their diagnostic log under ``eval-results/`` (gitignored).
"""

from __future__ import annotations

import asyncio
import gc
import inspect
import logging
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "spikes"))

from agent_runtimes_e2e import (  # noqa: E402
    _report,
    _run,
    keep_user_path,
    prepare,
    user_path_snapshot,
)

from dodaios.agent_runtimes import base, driver, gateway  # noqa: E402
from dodaios.agent_runtimes.base import RuntimeTurn  # noqa: E402
from dodaios.agent_runtimes.model_map import prepare_route  # noqa: E402
from dodaios.core import runtime_refs  # noqa: E402
from dodaios.core.config import load_config  # noqa: E402

log = logging.getLogger(__name__)

_SHARING_VIOLATION_WINERROR = 32
_DEFAULT_RMTREE_DELAYS_S: tuple[float, ...] = (0.05, 0.1, 0.2, 0.4, 0.8, 1.5, 2.0)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextmanager
def _serve(port: int):
    import uvicorn
    from fastapi import FastAPI

    from dodaios.ui.web.runtime_gateway_routes import router
    from dodaios.ui.web.surface_security import SurfaceSecurity

    app = FastAPI()
    app.include_router(router)
    guarded = SurfaceSecurity(app, control_key_validator=lambda token: False)
    config = uvicorn.Config(guarded, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                yield
                return
            time.sleep(0.05)
        raise RuntimeError("the gateway did not start")
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        if thread.is_alive():
            raise RuntimeError("the gateway did not stop")


class _ReplayUpstream:
    """``--replay``: answers in the subscription's Responses event format
    without calling ChatGPT, to check the runtime side when the allowance is
    used up. It remembers a word the way a model reading its history would."""

    @staticmethod
    def _texts(items: list[dict], role: str = "") -> list[str]:
        out: list[str] = []
        for item in items:
            if role and item.get("role") != role:
                continue
            content = item.get("content")
            if isinstance(content, str):
                out.append(content)
                continue
            for part in content or []:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    out.append(part["text"])
        return out

    async def stream(self, **kwargs):  # noqa: ANN003, ANN201 — mirrors SubscriptionReasoning
        texts = self._texts(kwargs["input"])
        # The first turn has no earlier answer in its history; the second
        # must find the word there.
        if not self._texts(kwargs["input"], "assistant"):
            answer = "READY"
        else:
            answer = "PELICAN" if any("PELICAN" in text for text in texts) else "UNKNOWN"
        message = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": answer, "annotations": []}],
        }
        response = {"id": "resp_1", "object": "response", "model": kwargs["model"]}
        yield {"type": "response.created", "response": {**response, "status": "in_progress"}}
        yield {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {**message, "status": "in_progress", "content": []},
        }
        yield {
            "type": "response.content_part.added",
            "item_id": "msg_1",
            "output_index": 0,
            "content_index": 0,
            "part": {"type": "output_text", "text": "", "annotations": []},
        }
        yield {
            "type": "response.output_text.delta",
            "item_id": "msg_1",
            "output_index": 0,
            "content_index": 0,
            "delta": answer,
        }
        yield {
            "type": "response.output_text.done",
            "item_id": "msg_1",
            "output_index": 0,
            "content_index": 0,
            "text": answer,
        }
        yield {"type": "response.output_item.done", "output_index": 0, "item": message}
        yield {
            "type": "response.completed",
            "response": {
                **response,
                "status": "completed",
                "output": [message],
                "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
            },
        }

    async def list_models(self) -> list[dict]:
        return [{"id": "gpt-replay", "label": "Replay", "context_length": 128000,
                 "max_output_tokens": 8192}]


async def _pick_model(wanted: str) -> str:
    if wanted:
        return wanted
    rows = await gateway._client("").list_models()  # noqa: SLF001 — a catalog call, no inference
    ids = [row["id"] for row in rows]
    light = [model for model in ids if any(word in model for word in ("luna", "mini", "spark"))]
    return (light or ids)[0]


async def main(name: str, provider: str, wanted: str) -> int:
    # This two-turn smoke may cause runtime retries. It cannot enforce a paid
    # one-call budget; refuse paid providers instead of silently overspending.
    if provider not in {"ollama", "local-openai", "openai-codex"}:
        raise ValueError("This multi-turn smoke supports local models and subscriptions only.")
    replay = wanted == "--replay"
    from dodaios.agent_chat import runner_api
    from dodaios.brain.model_catalog import ModelCatalog
    from dodaios.costs import ledger

    previous_client = gateway._client
    previous_ready = gateway.subscription_ready
    previous_build = runner_api.build_brain
    previous_catalog = gateway._CATALOG
    previous_ledger = ledger.ledger_path()
    previous_root = base.runtimes_root
    previous_url = runtime_refs.get_api_base_url()
    if wanted == "--replay":
        wanted = "gpt-replay"
        upstream = _ReplayUpstream()
        gateway._client = lambda account_id: upstream  # noqa: SLF001 — the spike's stand-in
        gateway.subscription_ready = lambda account_id="": True
        from tests.fakes.fake_runtime_brain import ReplayRuntimeBrain

        runner_api.build_brain = lambda provider, model: ReplayRuntimeBrain()
    try:
        tmp = Path(tempfile.mkdtemp(prefix=f"jarvis-{name}-gateway-e2e-"))
        base.runtimes_root = lambda: tmp / "agent_runtimes"
        ledger.set_ledger_path(tmp / "usage.db")
        gateway._CATALOG = ModelCatalog(cache_path=tmp / "catalog.json")
        result = 1
        body_failed = False
        try:
            result = await _check(name, provider, wanted, tmp, replay=replay)
            return result
        except BaseException:
            body_failed = True
            raise
        finally:
            await _teardown_run(
                name=name,
                tmp=tmp,
                previous_ledger=previous_ledger,
                previous_catalog=previous_catalog,
                keep_diagnostics=result != 0,
                suppress_errors=body_failed,
            )
    finally:
        gateway._client = previous_client
        gateway.subscription_ready = previous_ready
        runner_api.build_brain = previous_build
        gateway._CATALOG = previous_catalog
        ledger.set_ledger_path(previous_ledger)
        base.runtimes_root = previous_root
        runtime_refs.set_api_base_url(previous_url or "")


def _is_sharing_violation(exc: BaseException) -> bool:
    """Return whether *exc* is a Windows file-sharing violation (``WinError 32``)."""
    return (
        isinstance(exc, OSError)
        and getattr(exc, "winerror", None) == _SHARING_VIOLATION_WINERROR
    )


def _rmtree_with_retry(
    path: Path,
    *,
    delays: Sequence[float] = _DEFAULT_RMTREE_DELAYS_S,
    sleep: Callable[[float], None] = time.sleep,
    rmtree: Callable[[Path], None] = shutil.rmtree,
) -> None:
    """Remove *path* recursively, retrying boundedly on Windows ``WinError 32`` locks."""
    if not path.exists():
        return
    for attempt, delay in enumerate((*delays, None), start=1):
        try:
            rmtree(path)
            return
        except OSError as exc:
            if not _is_sharing_violation(exc) or delay is None:
                raise
            log.info(
                "Temporary directory %s still locked (WinError 32, attempt %d/%d); "
                "retrying in %.2fs: %s",
                path,
                attempt,
                len(delays) + 1,
                delay,
                exc,
            )
            gc.collect()
            sleep(delay)


def _path_prefixes(tmp: Path) -> tuple[str, ...]:
    candidates = {tmp}
    try:
        candidates.add(tmp.resolve())
    except OSError as exc:
        log.debug("Failed to resolve temp path %s during process scan: %s", tmp, exc)
    return tuple(sorted({os.path.normcase(os.path.normpath(str(p))) for p in candidates}))


def _matches_temp_dir(value: str, prefixes: tuple[str, ...]) -> bool:
    if not value:
        return False
    normal = os.path.normcase(os.path.normpath(value))
    return any(
        normal == prefix or normal.startswith(prefix.rstrip("\\/") + os.sep)
        for prefix in prefixes
    )


def _lingering_runtime_processes(tmp: Path) -> list[Any]:
    """Return running processes anchored in *tmp* (excluding this process)."""
    import psutil

    prefixes = _path_prefixes(tmp)
    own_pid = os.getpid()
    matched: dict[int, Any] = {}
    candidates: list[Any] = []
    try:
        candidates.extend(psutil.Process(own_pid).children(recursive=True))
    except (psutil.Error, OSError) as exc:
        log.debug("Failed to list direct child processes during cleanup: %s", exc)
    try:
        candidates.extend(psutil.process_iter(["pid"]))
    except (psutil.Error, OSError) as exc:
        log.debug("Failed to enumerate processes during cleanup: %s", exc)
    for proc in candidates:
        pid = getattr(proc, "pid", None)
        if not isinstance(pid, int) or pid == own_pid or pid in matched:
            continue
        try:
            cwd = proc.cwd()
        except (psutil.Error, OSError):  # process exited or access denied on unrelated OS process
            cwd = ""
        try:
            cmdline = proc.cmdline()
        except (psutil.Error, OSError):  # process exited or access denied on unrelated OS process
            cmdline = []
        if _matches_temp_dir(cwd, prefixes) or any(
            prefix in os.path.normcase(os.path.normpath(arg))
            for arg in cmdline
            for prefix in prefixes
        ):
            matched[pid] = proc
    return list(matched.values())


def _reap_lingering_runtime_processes(tmp: Path, *, timeout_s: float = 5.0) -> None:
    """Wait for or terminate any surviving processes anchored inside *tmp*."""
    import psutil

    matched = _lingering_runtime_processes(tmp)
    if not matched:
        return
    pids = [proc.pid for proc in matched]
    log.info("Waiting for lingering runtime process(es) %s under %s", pids, tmp)
    _gone, alive = psutil.wait_procs(matched, timeout=min(timeout_s, 1.0))
    if not alive:
        return
    for proc in alive:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            log.debug("Could not terminate lingering pid %s: %s", proc.pid, exc)
    _gone, alive = psutil.wait_procs(alive, timeout=min(timeout_s, 2.0))
    if not alive:
        return
    for proc in alive:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            log.debug("Could not kill lingering pid %s: %s", proc.pid, exc)
    psutil.wait_procs(alive, timeout=min(timeout_s, 2.0))


async def _close_gateway_resources() -> None:
    """Close cached gateway HTTP clients, refresh tasks, and provider brains."""
    for client in list(gateway._CLIENTS.values()):  # noqa: SLF001 — release pooled sockets
        pool = getattr(client, "_http_pool", None) or getattr(client, "http_pool", None)
        if pool is not None and callable(getattr(pool, "aclose", None)):
            await pool.aclose()
            continue
        for method_name in ("aclose", "close"):
            closer = getattr(client, method_name, None)
            if not callable(closer):
                continue
            outcome = closer()
            if inspect.isawaitable(outcome):
                await outcome
            break

    refresh_tasks = list(gateway._METADATA_REFRESH.values())  # noqa: SLF001 — cancel refreshes
    gateway._METADATA_REFRESH.clear()  # noqa: SLF001
    for task in refresh_tasks:
        task.cancel()
    if refresh_tasks:
        await asyncio.gather(*refresh_tasks, return_exceptions=True)

    gateway.reset()

    closing_tasks = list(gateway._CLOSING)  # noqa: SLF001 — wait for brain client closures
    if closing_tasks:
        await asyncio.gather(*closing_tasks, return_exceptions=True)


async def _teardown_run(
    *,
    name: str,
    tmp: Path,
    previous_ledger: Path,
    previous_catalog: Any,
    keep_diagnostics: bool,
    suppress_errors: bool,
) -> None:
    """Stop runtimes, close SQLite/gateway handles, save diagnostics, and remove *tmp*."""
    from dodaios.costs import ledger

    first_error: BaseException | None = None

    async def run_step(label: str, action: Callable[[], Any]) -> None:
        nonlocal first_error
        try:
            outcome = action()
            if inspect.isawaitable(outcome):
                await outcome
        except Exception as exc:  # noqa: BLE001 — teardown must complete all steps before failing
            log.warning("Gateway e2e cleanup step %s failed: %s", label, exc, exc_info=True)
            if first_error is None:
                first_error = exc

    await run_step("stop runtime driver", lambda: driver(name).stop())
    await run_step(
        "reap lingering runtime processes",
        lambda: asyncio.to_thread(_reap_lingering_runtime_processes, tmp),
    )
    await run_step("close gateway resources", _close_gateway_resources)
    await run_step("flush usage ledger", lambda: asyncio.to_thread(ledger.flush))
    # Gateway calls are metered: the ledger writer holds usage.db in this
    # folder open, so it is closed (pointed back) before the folder is removed
    # — on Windows an open file blocks removal.
    await run_step(
        "close usage ledger",
        lambda: asyncio.to_thread(ledger.set_ledger_path, previous_ledger),
    )
    gateway._CATALOG = previous_catalog  # noqa: SLF001 — restore prior catalog reference
    if keep_diagnostics:
        await run_step("keep diagnostics", lambda: _keep_diagnostics(name, tmp))
    gc.collect()
    await run_step("remove temporary directory", lambda: asyncio.to_thread(_rmtree_with_retry, tmp))
    if first_error is not None and not suppress_errors:
        raise first_error


def _keep_diagnostics(name: str, tmp: Path) -> None:
    """Retain the runtime's stderr and its own log files (Hermes writes the
    model call's failure to ``logs/*.log`` in its home, not to stderr)."""
    logs = [tmp / "runtime-stderr.log", *sorted((tmp / "agent_runtimes").rglob("*.log"))]
    parts = [
        f"===== {log.relative_to(tmp)} =====\n".encode() + log.read_bytes()
        for log in logs
        if log.is_file()
    ]
    if not parts:
        return
    target = ROOT / "eval-results" / f"{name}-{time.time_ns()}.log"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"\n".join(parts))
    print("diagnostic:", target)
    # Each file's tail inline too: a CI job log is read far more often than its artifacts.
    for part in parts:
        lines = part.decode("utf-8", errors="replace").splitlines()
        for line in [lines[0], *lines[1:][-25:]]:
            print("  |", line)


async def _check(name: str, provider: str, wanted: str, tmp: Path, *, replay: bool) -> int:
    workspace = tmp / "workspace"
    workspace.mkdir()
    keep_user_path()  # before detect(): it would run the app's PATH cleanup
    status = driver(name).detect(refresh=True)
    print("detect:", status.ready, status.problem)
    if not status.ready:
        return 2
    path_before = user_path_snapshot()
    await prepare(name)
    port = _free_port()
    with _serve(port):
        result = await _turns(name, provider, wanted, workspace, port, replay=replay)
    if user_path_snapshot() != path_before:
        print("user PATH changed: FAIL")
        return 1
    print("user PATH unchanged: yes")
    return result


async def _turns(name, provider, wanted, workspace, port, *, replay):
    runtime_refs.set_api_base_url(f"http://127.0.0.1:{port}")
    model = await _pick_model(wanted) if provider == "openai-codex" else wanted
    if replay:
        from dodaios.core.config import BrainProviderConfig, JarvisConfig, OllamaModelOptions

        replay_config = JarvisConfig()
        replay_config.brain.providers["ollama"] = BrainProviderConfig(
            models={model: OllamaModelOptions(num_ctx=128000)}
        )

        # No catalog lookup to a real server on the Chat Completions replay.
        if provider != "openai-codex":
            from dodaios.agent_runtimes.model_map import route_for

            route = route_for(replay_config, provider, model, agent_id="sub-e2e-agent")
        else:
            route = await prepare_route(replay_config, provider, model, agent_id="sub-e2e-agent")
    else:
        route = await prepare_route(load_config(), provider, model, agent_id="sub-e2e-agent")
    print("route:", route.provider, route.model, route.transport, route.base_url)
    print("limits:", route.context_window, route.max_output_tokens)
    turn = RuntimeTurn(
        agent_id="sub-e2e-agent",
        agent_name="Probe",
        session_id="society:sub-e2e-agent",
        workspace=workspace,
        route=route,
        resume=None,
        auto_approve=True,
        mcp_url=None,
        control_key=None,
    )
    started = time.monotonic()
    first, _io1 = await _run(name, turn, "Remember the word PELICAN. Reply with exactly: READY")
    print(f"turn 1 took {time.monotonic() - started:.1f} s")
    print("turn 1:", first.status, first.error, repr(first.result_text[:120]))
    turn.resume = first.vendor_session
    second, io2 = await _run(name, turn, "Which word did I ask you to remember? One word.")
    print("turn 2:", second.status, second.error, repr(second.result_text[:120]))
    _report("turn 2 (warm process)", io2)
    # The app restarted: the chat is opened, the runtime warms up (OpenClaw:
    # Gateway, bridge and a warm-up run answered by the gateway itself).
    await driver(name).stop()
    turn.resume = second.vendor_session
    warmed = time.monotonic()
    ready = await driver(name).warm(turn)
    print(f"warm-up: {ready} in {time.monotonic() - warmed:.1f} s")
    third, io3 = await _run(name, turn, "Which word did I ask you to remember? One word.")
    print("turn 3:", third.status, third.error, repr(third.result_text[:120]))
    _report("turn 3 (after warm-up)", io3)
    await driver(name).stop()
    ok = (
        first.status == "done"
        and second.status == "done"
        and third.status == "done"
        and "pelican" in second.result_text.lower()
    )
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    args = [*sys.argv[1:], "", "", ""]
    sys.exit(asyncio.run(main(args[0] or "hermes", args[1] or "openai-codex", args[2])))
