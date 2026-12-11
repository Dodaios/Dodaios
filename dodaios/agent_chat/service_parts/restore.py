"""Boot-time recovery: seal, reattach and resume the turns a restart cut off."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dodaios.agent_chat import service as _s

if TYPE_CHECKING:
    from dodaios.agent_chat.service import _Running


if TYPE_CHECKING:
    from dodaios.agent_chat.service_parts._host_state import AgentChatHostState as _HostBase
else:
    _HostBase = object


def _owner_record_path(db_path: str) -> Path | None:
    if not db_path or db_path == ":memory:":
        return None
    return Path(f"{db_path}.owner.json")


def _process_create_time(pid: int) -> float:
    try:
        import psutil
    except ImportError:
        _s.log.debug("agent chat: psutil unavailable; recording db owner without create_time")
        return 0.0
    try:
        return float(psutil.Process(pid).create_time())
    except (psutil.Error, OSError, ValueError) as exc:
        _s.log.debug("agent chat: could not read process create_time for pid %d: %s", pid, exc)
        return 0.0


def _pid_alive_stdlib(pid: int) -> bool:
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if handle:
                kernel32.CloseHandle(handle)
                return True
            return bool(kernel32.GetLastError() != 87)
        except OSError as exc:
            _s.log.debug("agent chat: OpenProcess check failed for pid %d: %s", pid, exc)
            return True
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        _s.log.debug("agent chat: db owner pid %d is no longer running", pid)
        return False
    except (PermissionError, OSError) as exc:
        _s.log.debug("agent chat: os.kill probe inconclusive for pid %d: %s", pid, exc)
        return True
    return True


def _pid_matches_live_process(pid: int, expected_created: float) -> bool:
    if pid <= 0:
        return False
    try:
        import psutil
    except ImportError:
        _s.log.debug("agent chat: psutil unavailable; falling back to stdlib pid probe")
        return _pid_alive_stdlib(pid)
    try:
        proc = psutil.Process(pid)
        if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
            return False
        if expected_created > 0.0 and abs(float(proc.create_time()) - expected_created) > 5.0:
            return False
        return True
    except psutil.NoSuchProcess:
        _s.log.debug("agent chat: db owner pid %d no longer exists", pid)
        return False
    except psutil.AccessDenied:
        _s.log.debug("agent chat: db owner pid %d exists (access denied)", pid)
        return True
    except (psutil.Error, OSError, ValueError) as exc:
        _s.log.debug("agent chat: could not inspect db owner pid %d: %s", pid, exc)
        return True


def _write_db_owner(db_path: str) -> None:
    """Record this real app process as the live owner of ``db_path``."""
    path = _owner_record_path(db_path)
    if path is None:
        return
    from dodaios.agent_chat import turn_host_client

    pid = os.getpid()
    payload = {
        "pid": pid,
        "create_time": _process_create_time(pid),
        "turn_host_state": str(turn_host_client._state_path()),
        "turn_host_spool": str(turn_host_client.spool_dir()),
    }
    tmp = path.with_name(f"{path.name}.{pid}.tmp")
    try:
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        _s.log.debug("agent chat: could not record db owner %s: %s", path, exc)
        try:
            tmp.unlink(missing_ok=True)
        except OSError as cleanup_exc:
            _s.log.debug("agent chat: could not remove temp db owner %s: %s", tmp, cleanup_exc)


def _read_db_owner(db_path: str) -> dict[str, Any] | None:
    path = _owner_record_path(db_path)
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _s.log.debug("agent chat: db owner file %s unreadable: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def _owner_is_live_other_process(owner: dict[str, Any] | None) -> int | None:
    """Return the owner's PID when another live process currently owns this DB."""
    if not owner:
        return None
    try:
        pid = int(owner.get("pid") or 0)
    except (TypeError, ValueError) as exc:
        _s.log.debug("agent chat: invalid db owner pid %r: %s", owner.get("pid"), exc)
        return None
    if pid <= 0 or pid == os.getpid():
        return None
    try:
        expected_created = float(owner.get("create_time") or 0.0)
    except (TypeError, ValueError) as exc:
        _s.log.debug("agent chat: invalid db owner create_time: %s", exc)
        expected_created = 0.0
    return pid if _pid_matches_live_process(pid, expected_created) else None


def _recorded_turn_host_may_hold_turns(owner: dict[str, Any] | None) -> bool:
    """Whether the turn host recorded for this DB is still alive or has spooled turns."""
    if not owner:
        return False
    spool_raw = str(owner.get("turn_host_spool") or "").strip()
    if spool_raw:
        try:
            if any(Path(spool_raw).glob("*.json")):
                return True
        except OSError as exc:
            _s.log.debug("agent chat: recorded turn host spool unreadable: %s", exc)
    state_raw = str(owner.get("turn_host_state") or "").strip()
    if not state_raw:
        return False
    from dodaios.agent_chat import turn_host_client

    state = turn_host_client._read_state(Path(state_raw))
    return turn_host_client._host_alive(state)


class RestoreMixin(_HostBase):
    """Boot-time recovery: seal, reattach and resume the turns a restart cut off."""

    def start_restart_recovery(self) -> None:
        """Queue the previous process's messages and waits again, on the app loop.

        Called once by the app when it builds the service; tests and tools call
        :meth:`recover_after_restart` themselves.
        """
        loop, on_loop = _s._app_loop()
        if loop is None or self._restart_recovery_task is not None:
            return
        if on_loop:
            self._restart_recovery_task = loop.create_task(
                self.recover_after_restart(), name="agent-chat-restart-recovery"
            )
        else:
            self._restart_recovery_task = asyncio.run_coroutine_threadsafe(
                self.recover_after_restart(), loop
            )

    async def recover_after_restart(self) -> None:
        """Take up the work a restart interrupted (durable queue, parked waits).

        Each part is best effort and independent: a failure is logged and never
        stops the other, nor the app.
        """
        from dodaios.agent_chat.send_queue import recover_waiting

        try:
            restored = await recover_waiting(self)
            if restored:
                _s.log.info(
                    "agent chat: %d waiting message(s) queued again after a restart", restored
                )
        except Exception:  # noqa: BLE001 - the chats recover one by one when opened
            _s.log.warning("agent chat: queue recovery failed", exc_info=True)
        try:
            await self.parked_work.rehydrate()
        except Exception:  # noqa: BLE001 - the delegates' own reports still arrive
            _s.log.warning("agent chat: parked wait recovery failed", exc_info=True)
        try:
            from dodaios.agent_chat import side_threads

            await side_threads.recover(self)
        except Exception:  # noqa: BLE001 - a side thread's own log stays readable
            _s.log.warning("agent chat: side thread recovery failed", exc_info=True)
        try:
            from dodaios.society.boot_sweep import sweep_open_jobs

            await sweep_open_jobs()
        except Exception:  # noqa: BLE001 - job_status settles a job when it is read
            _s.log.warning("agent chat: open jobs not swept", exc_info=True)

    def _claim_or_check_db_owner(self) -> tuple[bool, dict[str, Any] | None, bool]:
        """Claim DB ownership in host mode, or report whether another live app owns it."""
        from dodaios.agent_chat import turn_host_client

        db_path = str(getattr(self.store, "_path", "") or "")
        in_host_mode = turn_host_client.host_available()
        if in_host_mode:
            _write_db_owner(db_path)
            return True, None, False
        owner = _read_db_owner(db_path)
        live_pid = _owner_is_live_other_process(owner)
        if live_pid is not None:
            _s.log.info(
                "agent chat: skipping orphan sealing — process %d owns %s",
                live_pid,
                db_path,
            )
            return False, owner, True
        return False, owner, False

    def _remote_turn_record(
        self, session_id: str, turn_id: str, started_ms: int
    ) -> dict[str, Any] | None:
        """Return stored or inferred resume metadata for a remotely running turn."""
        try:
            saved = self.store.get_remote_turn(session_id, turn_id)
        except sqlite3.Error as exc:
            _s.log.debug("agent chat %s: remote turn lookup failed: %s", session_id, exc)
            saved = None
        if saved is not None:
            return saved
        session = self.store.get_session(session_id)
        if session is None:
            return None
        from dodaios.agent_chat.remote_turn_resume import build_fallback_cloud_record

        return build_fallback_cloud_record(
            session,
            _s.session_runner(session),
            turn_id,
            started_ms,
            self.store.list_events(session_id),
        )

    def _partition_orphans(
        self,
        orphans: list[tuple[str, str, int, int]],
        *,
        has_loop: bool,
        in_host_mode: bool,
        owner: dict[str, Any] | None,
    ) -> tuple[
        list[tuple[str, str, int, int]],
        list[tuple[str, str, int, int, dict[str, Any]]],
        int,
    ]:
        """Defer or preserve turns a live turn host or remote runner holds; seal the rest."""
        from dodaios.agent_chat import turn_host_client

        hosted_possible: bool | None = None
        recorded_host_possible: bool | None = None
        deferred_hosted: list[tuple[str, str, int, int]] = []
        deferred_remote: list[tuple[str, str, int, int, dict[str, Any]]] = []
        sealed = 0
        for session_id, turn_id, started_ms, last_ms in orphans:
            if not turn_id:
                continue
            remote_rec = self._remote_turn_record(session_id, turn_id, started_ms)
            if remote_rec is not None:
                if has_loop:
                    deferred_remote.append((session_id, turn_id, started_ms, last_ms, remote_rec))
                continue
            if self._may_be_hosted(session_id, turn_id):
                if has_loop:
                    if hosted_possible is None:
                        hosted_possible = turn_host_client.may_hold_turns()
                    if hosted_possible:
                        deferred_hosted.append((session_id, turn_id, started_ms, last_ms))
                        continue
                if not in_host_mode:
                    if recorded_host_possible is None:
                        recorded_host_possible = _recorded_turn_host_may_hold_turns(owner)
                    if recorded_host_possible:
                        continue
            self.store.append_event(session_id, _s._orphan_event(turn_id, started_ms, last_ms))
            sealed += 1
        return deferred_hosted, deferred_remote, sealed

    def _hold_for_reattach(self, session_id: str, turn_id: str) -> _Running:
        held = _s._Running(turn_id, asyncio.Event())
        held.setup_task = None
        self._running[session_id] = held
        self._held_for_reattach.add(session_id)
        return held

    def _schedule_on_loop(
        self, loop: asyncio.AbstractEventLoop, on_loop: bool, coro: Any, name: str
    ) -> Any:
        if on_loop:
            return loop.create_task(coro, name=name)
        return asyncio.run_coroutine_threadsafe(coro, loop)

    def _seal_orphaned_turns(self) -> None:
        """Close every turn a previous process left open.

        The runner's task lives in memory, so a turn that was running when the
        app quit, crashed or was restarted can never send another event: its
        CLI's pipe went with the old process. Left open, the thread showed
        "Working" for ever and froze on the last line the old process wrote,
        while the agent's real ending never arrived (2026-10-05). This service
        is built once per process, before it runs a turn of its own, so every
        open turn here is such an orphan. It ends as failed, stamped with the
        last moment the session heard anything, so the thread list keeps its
        order. A CLI that outlived its parent is not hunted down here: a stop
        by folder would also hit the person's own terminals in that folder.

        Two kinds of turns survive restarts instead:
        * Provider-cloud turns and detached POSIX SSH turns keep running off
          this computer and are carried on by :meth:`_reattach_remote_turns`.
        * Local thread turns (surface ``agent``) run in the turn host
          (``turn_host_client``) and are carried on by :meth:`_reattach_hosted`.
        """
        in_host_mode, owner, owned_elsewhere = self._claim_or_check_db_owner()
        if owned_elsewhere:
            return
        try:
            orphans = self.store.open_turns()
        except sqlite3.Error:
            _s.log.warning(
                "agent chat: could not look for turns a restart left open", exc_info=True
            )
            return
        loop, on_loop = _s._app_loop()
        if loop is None and orphans:
            _s.log.warning(
                "agent chat: built outside the app's loop, so open thread turns "
                "cannot be carried on"
            )
        deferred_hosted, deferred_remote, sealed = self._partition_orphans(
            orphans, has_loop=loop is not None, in_host_mode=in_host_mode, owner=owner
        )
        if sealed:
            _s.log.info("agent chat: closed %d turn(s) a restart left open", sealed)
        if deferred_hosted and loop is not None:
            for session_id, turn_id, _started, _last in deferred_hosted:
                self._hold_for_reattach(session_id, turn_id)
            self._reattach_task = self._schedule_on_loop(
                loop, on_loop, self._reattach_hosted(deferred_hosted), "agent-chat-reattach"
            )
        if deferred_remote and loop is not None:
            for session_id, turn_id, _started, _last, _rec in deferred_remote:
                self._hold_for_reattach(session_id, turn_id)
            self._remote_reattach_task = self._schedule_on_loop(
                loop,
                on_loop,
                self._reattach_remote_turns(deferred_remote),
                "agent-chat-remote-reattach",
            )

    async def wait_reattached(self) -> None:
        """Until the restart's hosted and remote turns are reattached or sealed."""
        for task in (self._reattach_task, getattr(self, "_remote_reattach_task", None)):
            if task is None:
                continue
            if isinstance(task, asyncio.Future):
                await task
            else:
                await asyncio.wrap_future(task)

    def _turn_runner(self, session_id: str, turn_id: str) -> str:
        """Runner recorded on ``turn_started`` for ``turn_id``, or ``""``."""
        if not turn_id:
            return ""
        try:
            events = self.store.list_events(session_id, tail=200)
        except sqlite3.Error as exc:
            _s.log.debug("agent chat %s: turn runner lookup failed: %s", session_id, exc)
            return ""
        for ev in reversed(events):
            if ev.get("kind") != "turn_started":
                continue
            payload = ev.get("payload") or {}
            if str(payload.get("turn_id") or "") == turn_id:
                return str(payload.get("runner") or "")
        return ""

    def _may_be_hosted(self, session_id: str, turn_id: str = "") -> bool:
        session = self.store.get_session(session_id)
        if session is None:
            return False
        if session.surface == "agent":
            return True
        if session.surface != "jarvis":
            return False
        runner = self._turn_runner(session_id, turn_id) if turn_id else ""
        if not runner:
            runner = _s.session_runner(session)
        return runner != "brain" and _s.supports_cli_runner(runner)

    async def _reattach_hosted(self, orphans: list[tuple[str, str, int, int]]) -> None:
        """Carry on every open thread turn whose CLI the turn host still holds."""
        try:
            await self._reattach_hosted_turns(orphans)
        except asyncio.CancelledError:
            # Shutdown mid-reattach: the turns stay open and their CLIs stay
            # in the host for the next process (``_stop_reattach``).
            raise
        except Exception:  # noqa: BLE001 — a held thread must never stay on Working
            _s.log.exception("agent chat: reattaching thread turns failed")
            for session_id, turn_id, started_ms, last_ms in orphans:
                held = self._running.get(session_id)
                if held is None or held.turn_id != turn_id or held.task is not None:
                    continue
                self._running.pop(session_id, None)
                held.ready.set()
                if self.store.turn_terminal(session_id, turn_id) is None:
                    self._publish_event(session_id, _s._orphan_event(turn_id, started_ms, last_ms))

    async def _seal_unreattached_turn(
        self,
        session_id: str,
        turn_id: str,
        started_ms: int,
        last_ms: int,
        held: _Running | None,
        *,
        host_reachable: bool,
    ) -> None:
        if held is not None and held.turn_id == turn_id and held.task is None:
            self._running.pop(session_id, None)
            self._held_for_reattach.discard(session_id)
            held.ready.set()
        if self.store.turn_terminal(session_id, turn_id) is None:
            _s.log.info(
                "agent chat: turn %s ended by the restart (turn host %s)",
                turn_id,
                "does not hold it" if host_reachable else "not reachable",
            )
            self._publish_event(session_id, _s._orphan_event(turn_id, started_ms, last_ms))
            from dodaios.agent_chat import side_threads

            if side_threads.is_side_thread(self, session_id):
                await side_threads.on_turn_ended(self, session_id)

    async def _reattach_hosted_turns(self, orphans: list[tuple[str, str, int, int]]) -> None:
        from dodaios.agent_chat import turn_host_client

        client = None
        for delay in (0.0, 5.0, 15.0, 30.0):
            if delay:
                await asyncio.sleep(delay)
            client = await turn_host_client.get_client(start=False)
            # Patience only for a host that is alive but busy; a spool alone
            # is read at once.
            if client is not None or not await asyncio.to_thread(turn_host_client.host_running):
                break
        by_turn: dict[str, Any] = {}
        if client is not None:
            for host_id, info in list(client.turns.items()):
                meta = info.get("meta") or {}
                by_turn[str(meta.get("turn_id") or "")] = ("host", host_id)
        for record in turn_host_client.read_spool():
            meta = record.get("meta") or {}
            by_turn.setdefault(str(meta.get("turn_id") or ""), ("spool", record))
        open_ids = {turn_id for _sid, turn_id, _s, _l in orphans}
        resumed = 0
        for session_id, turn_id, started_ms, last_ms in orphans:
            held = self._running.get(session_id)
            source = by_turn.get(turn_id)
            proc = None
            try:
                if source is not None and source[0] == "host" and client is not None:
                    proc = await client.attach(source[1])
                elif source is not None and source[0] == "spool":
                    proc = turn_host_client.spooled_cli(source[1])
            except (ConnectionError, OSError, ValueError, KeyError):
                _s.log.warning("agent chat: could not reattach turn %s", turn_id, exc_info=True)
                proc = None
            if proc is None or held is None or held.turn_id != turn_id:
                await self._seal_unreattached_turn(
                    session_id,
                    turn_id,
                    started_ms,
                    last_ms,
                    held,
                    host_reachable=client is not None,
                )
                continue
            self._held_for_reattach.discard(session_id)
            self._resume_hosted_turn(session_id, held, proc)
            resumed += 1
        # A CLI the host holds for a turn nobody has open any more (closed by
        # an older build, deleted thread) has no reader: end it.
        for turn_id, source in by_turn.items():
            if not turn_id or turn_id in open_ids:
                continue
            try:
                if source[0] == "host" and client is not None:
                    stray = await client.attach(source[1])
                    if stray is not None:
                        stray.kill()
                        stray.release()
                elif source[0] == "spool":
                    turn_host_client.spooled_cli(source[1]).release()
            except (ConnectionError, OSError, ValueError, KeyError):
                _s.log.warning("agent chat: stray hosted turn %s not ended", turn_id, exc_info=True)
        if resumed:
            # Let each resumed task execute up to its first await so lead turns
            # register tool_context and arm ChatApprovalBridge before the MCP
            # proxy unblocks queued requests from detached CLIs.
            await asyncio.sleep(0)
            _s.log.info("agent chat: carried on %d hosted turn(s) across a restart", resumed)
        if client is not None and client.connected:
            client.sync_mcp_upstream(ready=True)

    def _resume_hosted_turn(self, session_id: str, run: _Running, proc: Any) -> None:
        """Run the rest of a reattached thread or lead turn as this session's task."""
        from dodaios.agent_chat.runner_cli import resume_hosted_cli_turn

        session = self.store.get_session(session_id)
        assert session is not None
        turn_id = run.turn_id
        meta = dict(getattr(proc, "meta", {}) or {})
        runner = str(meta.get("runner") or "")
        kit = _s.kit_for(session.surface)
        if session.surface == "jarvis":
            from dodaios.agent_chat import side_threads

            parent = side_threads.parent_of(self, session_id)
            if parent:
                from dodaios.core.image_references import register_chat_parent

                register_chat_parent(session_id, parent)
                if isinstance(getattr(self, "_always_allowed", None), dict):
                    self._always_allowed[session_id] = self.always_allowed(parent)
        bus = self._bus()
        as_jarvis = bool(meta.get("identity")) or (
            session.surface == "jarvis" and kit.brain_runner and kit.cli_seats
        )
        handle = _s.TurnHandle(
            session=session,
            turn_id=turn_id,
            emit=lambda ev: self._emit(session_id, ev),
            request_approval=lambda call_id, name, args, summary: self._ask(
                session_id, turn_id, call_id, name, args, summary
            ),
            cancel=run.cancel,
            history=self.store.list_events(session_id),
            assistant_name=self._assistant_name(),
            bus=bus,
            surface=session.surface,
            stance=str(meta.get("stance") or "")
            or (session.permission_mode if kit.uses_stance else ""),
            output_language=str(meta.get("output_language") or ""),
            control_service=self,
            # The CLI still reads its stdin after the restart: without this, a
            # message sent mid-turn could not reach it, and "Send now" stopped
            # the whole turn, its sub-agents with it.
            on_steer=lambda writer: self._set_steerer(session_id, turn_id, writer),
            on_conversation=lambda vendor: self._keep_conversation(session, vendor),
        )
        superseded = self._hold_unanswered_approvals(session_id, turn_id, handle.history)
        left_open = _s._questions_left_open(turn_id, handle.history)
        resume_kwargs: dict[str, Any] = {}
        if as_jarvis:
            resume_kwargs["bridge"] = self._bridge_for(bus)
            resume_kwargs["always_allowed"] = self.always_allowed(session_id)
        self._launch_resumed_turn(
            session=session,
            run=run,
            runner=runner,
            kit=kit,
            superseded=superseded,
            left_open=left_open,
            resume_coro=resume_hosted_cli_turn(handle, proc, **resume_kwargs),
            task_name=f"agent-chat-{turn_id[:8]}",
            crash_label="reattached",
        )

    def _launch_resumed_turn(
        self,
        *,
        session: Any,
        run: _Running,
        runner: str,
        kit: Any,
        superseded: list[str],
        left_open: dict[str, list[dict[str, Any]]],
        resume_coro: Any,
        task_name: str,
        crash_label: str,
    ) -> None:
        session_id = session.session_id
        turn_id = run.turn_id

        async def _carry_on() -> None:
            finished = False
            try:
                for approval_id in superseded:
                    await self._emit(
                        session_id,
                        _s.make_event(
                            "approval_resolved",
                            {"turn_id": turn_id, "approval_id": approval_id, "decision": "expired"},
                        ),
                    )
                for question_id, answers in left_open.items():
                    await self._emit(
                        session_id,
                        _s.make_event(
                            "question_resolved",
                            {"turn_id": turn_id, "question_id": question_id, "answers": answers},
                        ),
                    )
                vendor = await resume_coro
                finished = True
                if vendor and vendor != session.vendor_session:
                    self.store.keep_vendor_session(session, vendor)
            except asyncio.CancelledError:
                if not run.detached:
                    await self._emit(
                        session_id,
                        _s.make_event(
                            "turn_finished",
                            {
                                "turn_id": turn_id,
                                "status": "cancelled",
                                "duration_ms": 0,
                                "usage": {},
                                "error": None,
                            },
                        ),
                    )
                raise
            except _s.TurnHandedOver:
                run.detached = True
                _s.log.info("agent chat turn %s handed over to another app process", turn_id)
            except Exception as exc:  # noqa: BLE001 — a runner bug must not leave the UI spinning
                _s.log.exception("agent chat: %s turn %s crashed", crash_label, turn_id)
                await self._emit(
                    session_id,
                    _s.make_event(
                        "turn_finished",
                        {
                            "turn_id": turn_id,
                            "status": "error",
                            "duration_ms": 0,
                            "usage": {},
                            "error": f"{type(exc).__name__}: {exc}",
                        },
                    ),
                )
            finally:
                await self._cleanup_resumed_turn(session, run, runner, kit, finished=finished)

        run.task = asyncio.create_task(_carry_on(), name=task_name)
        run.ready.set()

    async def _cleanup_resumed_turn(
        self,
        session: Any,
        run: _Running,
        runner: str,
        kit: Any,
        *,
        finished: bool,
    ) -> None:
        session_id = session.session_id
        turn_id = run.turn_id
        if session.surface in ("jarvis", "society") and not run.detached:
            from dodaios.society.browser.tool import stop_chat_browser

            await stop_chat_browser(session_id)
        if self._running.get(session_id) is run:
            self._running.pop(session_id, None)
        await self._make_waiting_move(session_id)
        for aid in self.pending_approvals(session_id):
            fut = self._approvals.pop(aid, None)
            self._approval_session.pop(aid, None)
            if fut is not None and not fut.done():
                fut.set_result("cancel")
        for key in [k for k in self._unanswered if k[:2] == (session_id, turn_id)]:
            self._unanswered.pop(key, None)
        self._cancel_questions(session_id)
        await self._finish_resumed_prompts(session_id, turn_id, runner, kit, finished)
        if not run.detached:
            await self._finish_resumed_lead_hooks(session, turn_id, finished=finished)
            from dodaios.agent_chat import send_queue

            send_queue.wake(self, session_id)

    async def _finish_resumed_lead_hooks(
        self, session: Any, turn_id: str, *, finished: bool
    ) -> None:
        if session.surface != "jarvis":
            return
        session_id = session.session_id
        if finished:
            _s.lead_compaction.schedule_after_turn(self, session)
        from dodaios.agent_chat import side_threads

        if side_threads.is_side_thread(self, session_id):
            await side_threads.on_turn_ended(self, session_id)
        if hasattr(self, "_controls"):
            read_only = session.permission_mode in ("plan", "read-only")
            await self._controls.turn_completed(session_id, turn_id, "", True, read_only)

    async def _finish_resumed_prompts(
        self, session_id: str, turn_id: str, runner: str, kit: Any, finished: bool
    ) -> None:
        """Emit end-of-turn question/plan/draft cards once a resumed turn finishes."""
        if not finished:
            return
        if kit.turn_prompts:
            try:
                await self._open_turn_prompts(session_id, turn_id, runner)
            except Exception:  # broad-except: a missing card leaves the reply readable
                _s.log.exception("agent chat: end-of-turn card failed for %s", turn_id)
        try:
            await self._open_turn_drafts(session_id, turn_id)
        except Exception:  # broad-except: a missing draft card leaves the reply readable
            _s.log.exception("agent chat: draft card failed for %s", turn_id)

    async def _reattach_remote_turns(
        self, items: list[tuple[str, str, int, int, dict[str, Any]]]
    ) -> None:
        """Start reattachment tasks for every open cloud or detached-SSH turn."""
        resumed = 0
        for session_id, turn_id, started_ms, last_ms, record in items:
            held = self._running.get(session_id)
            session = self.store.get_session(session_id)
            if held is None or held.turn_id != turn_id or session is None:
                if held is not None and held.turn_id == turn_id and held.task is None:
                    self._running.pop(session_id, None)
                    self._held_for_reattach.discard(session_id)
                    held.ready.set()
                continue
            self._held_for_reattach.discard(session_id)
            try:
                self._resume_remote_turn(session_id, held, record)
                resumed += 1
            except (KeyError, ValueError, TypeError, RuntimeError, sqlite3.Error):
                _s.log.exception("agent chat: remote reattach failed for turn %s", turn_id)
                self._running.pop(session_id, None)
                held.ready.set()
                if self.store.turn_terminal(session_id, turn_id) is None:
                    self._publish_event(session_id, _s._orphan_event(turn_id, started_ms, last_ms))
        if resumed:
            _s.log.info("agent chat: reattached %d remote/cloud turn(s) across a restart", resumed)

    def _build_remote_handle(
        self, session: Any, run: _Running
    ) -> tuple[Any, list[str], dict[str, list[dict[str, Any]]]]:
        session_id = session.session_id
        turn_id = run.turn_id
        kit = _s.kit_for(session.surface)
        history = self.store.list_events(session_id)
        handle = _s.TurnHandle(
            session=session,
            turn_id=turn_id,
            emit=lambda ev: self._emit(session_id, ev),
            request_approval=lambda call_id, name, args, summary: self._ask(
                session_id, turn_id, call_id, name, args, summary
            ),
            cancel=run.cancel,
            history=history,
            assistant_name=self._assistant_name(),
            bus=self._bus(),
            surface=session.surface,
            stance=session.permission_mode if kit.uses_stance else "",
            control_service=self,
            on_steer=lambda writer: self._set_steerer(session_id, turn_id, writer),
            on_conversation=lambda vendor: self._keep_conversation(session, vendor),
            on_remote_turn=lambda kind, state: self._note_remote_turn(
                session_id, turn_id, kind, state
            ),
        )
        superseded = self._hold_unanswered_approvals(session_id, turn_id, history)
        left_open = _s._questions_left_open(turn_id, history)
        return handle, superseded, left_open

    def _resume_remote_turn(
        self, session_id: str, run: _Running, record: dict[str, Any]
    ) -> None:
        """Run the rest of a remotely executing turn (cloud or detached SSH)."""
        from dodaios.agent_chat.remote_turn_resume import resume_remote_turn

        session = self.store.get_session(session_id)
        assert session is not None
        turn_id = run.turn_id
        state = record.get("state") or {}
        runner = str(state.get("runner") or _s.session_runner(session))
        kit = _s.kit_for(session.surface)
        handle, superseded, left_open = self._build_remote_handle(session, run)
        self._launch_resumed_turn(
            session=session,
            run=run,
            runner=runner,
            kit=kit,
            superseded=superseded,
            left_open=left_open,
            resume_coro=resume_remote_turn(handle, record, wake=run.wake),
            task_name=f"agent-chat-remote-{turn_id[:8]}",
            crash_label="remote reattached",
        )

    def _open_turn_for_session(self, session_id: str) -> tuple[str, int] | None:
        """Return ``(turn_id, started_ms)`` if the session's latest turn is still open."""
        events = self.store.list_events(session_id)
        for ev in reversed(events):
            kind = ev.get("kind")
            payload = ev.get("payload") or {}
            if kind == "turn_finished":
                return None
            if kind == "turn_started":
                tid = str(payload.get("turn_id") or "")
                return (tid, int(ev.get("ts_ms") or 0)) if tid else None
        return None

    def _latest_restarted_turn(self, session_id: str) -> tuple[str, int] | None:
        """Return ``(turn_id, started_ms)`` when the latest turn ended with ``APP_RESTARTED``."""
        events = self.store.list_events(session_id)
        target_tid = ""
        for ev in reversed(events):
            kind = ev.get("kind")
            payload = ev.get("payload") or {}
            if kind == "turn_finished":
                if str(payload.get("error") or "") != _s._ORPHANED_TURN_ERROR:
                    return None
                target_tid = str(payload.get("turn_id") or "")
                break
            if kind == "turn_started":
                return None
        if not target_tid:
            return None
        for ev in reversed(events):
            if ev.get("kind") == "turn_started":
                payload = ev.get("payload") or {}
                if str(payload.get("turn_id") or "") == target_tid:
                    return target_tid, int(ev.get("ts_ms") or 0)
        return target_tid, 0

    async def _recover_legacy_cloud_turn(
        self, session_id: str, turn_id: str, started_ms: int
    ) -> None:
        """Probe a previously ``APP_RESTARTED`` cloud turn and reopen it if it progressed."""
        from dodaios.agent_chat.remote_turn_resume import probe_legacy_restarted_cloud_turn

        session = self.store.get_session(session_id)
        if session is None or self.is_running(session_id) or session_id in self._preparing:
            return
        runner = _s.session_runner(session)
        history = self.store.list_events(session_id)
        try:
            record = await probe_legacy_restarted_cloud_turn(
                session, runner, turn_id, started_ms, history
            )
        except asyncio.CancelledError:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error):
            _s.log.debug("agent chat %s: legacy cloud probe failed", session_id, exc_info=True)
            return
        if record is None or self.is_running(session_id) or session_id in self._preparing:
            return
        try:
            reopened = self.store.reopen_restarted_turn(session_id, turn_id)
        except sqlite3.Error as exc:
            _s.log.warning(
                "agent chat %s: could not reopen cloud turn %s: %s", session_id, turn_id, exc
            )
            return
        if not reopened:
            return
        await self._emit(session_id, _s.make_event("turn_resumed", {"turn_id": turn_id}))
        held = _s._Running(turn_id, asyncio.Event())
        held.setup_task = None
        self._running[session_id] = held
        self._resume_remote_turn(session_id, held, record)

    def _spawn_remote_background_task(
        self, loop: asyncio.AbstractEventLoop, on_loop: bool, coro: Any, name: str
    ) -> None:
        def _start() -> None:
            task = loop.create_task(coro, name=name)
            self._remote_reattach_tasks.add(task)
            task.add_done_callback(self._remote_reattach_tasks.discard)

        if on_loop:
            _start()
        else:
            loop.call_soon_threadsafe(_start)

    def ensure_remote_reattach(self, session_id: str, *, force: bool = False) -> bool:
        """Wake an active remote reattach, start one for an open turn, or probe legacy clouds."""
        run = self._running.get(session_id)
        if run is not None and (run.task is None or not run.task.done()):
            wake = getattr(run, "wake", None)
            if wake is not None:
                wake.set()
            return self._is_remote_persistent_turn(session_id, run.turn_id)
        if session_id in self._preparing:
            return False
        loop, on_loop = _s._app_loop()
        if loop is None:
            return False
        open_turn = self._open_turn_for_session(session_id)
        if open_turn is not None:
            turn_id, started_ms = open_turn
            record = self._remote_turn_record(session_id, turn_id, started_ms)
            if record is not None:
                held = self._hold_for_reattach(session_id, turn_id)
                item = (session_id, turn_id, started_ms, started_ms, record)
                self._spawn_remote_background_task(
                    loop,
                    on_loop,
                    self._reattach_remote_turns([item]),
                    f"agent-chat-open-remote-{turn_id[:8]}",
                )
                return bool(held)
            return False
        session = self.store.get_session(session_id)
        if session is None:
            return False
        from dodaios.agent_chat.remote_turn_resume import is_recoverable_cloud_session

        if not is_recoverable_cloud_session(session, _s.session_runner(session)):
            return False
        restarted = self._latest_restarted_turn(session_id)
        if restarted is None:
            return False
        turn_id, started_ms = restarted
        key = (session_id, turn_id)
        if not force and key in self._legacy_cloud_checked:
            return False
        self._legacy_cloud_checked.add(key)
        self._spawn_remote_background_task(
            loop,
            on_loop,
            self._recover_legacy_cloud_turn(session_id, turn_id, started_ms),
            f"agent-chat-legacy-cloud-{turn_id[:8]}",
        )
        return True

    def _hold_unanswered_approvals(
        self, session_id: str, turn_id: str, history: list[dict[str, Any]]
    ) -> list[str]:
        """Keep a restart's open approval cards for the CLI to ask again.

        The previous process waited on the card's answer when it quit; the CLI
        in the turn host still waits on its permission prompt, and the host
        replays that line because it was never acknowledged, so the resumed
        runner asks again. That question must reuse the card already on screen:
        a fresh id left the old card on top of the composer, and its buttons
        answered "no such pending approval" for ever (2026-10-06). The newest
        open card per tool call is held for :meth:`_ask`; the ids returned are
        older duplicates (or cards without a call id) that only get closed.
        """
        open_by_call: dict[str, list[str]] = {}
        resolved: set[str] = set()
        for event in history:
            payload = event.get("payload") or {}
            if str(payload.get("turn_id") or "") != turn_id:
                continue
            approval_id = str(payload.get("approval_id") or "")
            if not approval_id:
                continue
            if event.get("kind") == "approval_resolved":
                resolved.add(approval_id)
            elif event.get("kind") == "approval_required":
                call_id = str(payload.get("call_id") or "")
                open_by_call.setdefault(call_id, []).append(approval_id)
        superseded: list[str] = []
        for call_id, ids in open_by_call.items():
            still_open = [aid for aid in dict.fromkeys(ids) if aid not in resolved]
            if not still_open:
                continue
            if call_id:
                self._unanswered[(session_id, turn_id, call_id)] = still_open[-1]
                still_open = still_open[:-1]
            superseded.extend(still_open)
        return superseded

    def _retire_cli_seats(self) -> None:
        """Move chats off a CLI seat their surface no longer offers.

        The front page's chat runs on provider APIs only (``cli_seats``).
        A session opened before that — a Codex or Antigravity seat, or a
        Claude one carrying a Claude Code model id — would otherwise show a
        provider its own picker does not list, or send the endpoint a model
        name only the CLI understands. It moves to the API row of the same
        brand instead (``catalog.api_seat``), keeping its title, its folder,
        its permission mode and its whole transcript.

        Once per database, not once per boot (``data_version``): it rewrites
        a pick, and a pick made afterwards — a live model id the curated
        list does not carry — must survive every later start untouched.
        """
        if self.store.data_version() >= _s._CLI_SEATS_RETIRED:
            return
        for surface in _s.SURFACES:
            if _s.kit_for(surface).cli_seats:
                continue
            for row in _s.PROVIDER_ROWS:
                # Rows that were always an API seat have nothing to migrate.
                if row.runner == "api":
                    continue
                for session in self.store.sessions_on(surface, row.id):
                    provider, model = _s.api_seat(session.provider, session.model)
                    if (provider, model) == (session.provider, session.model):
                        continue
                    self.store.reseat_session(session.session_id, provider=provider, model=model)
                    _s.log.info(
                        "agent chat: %s left the %s CLI seat for %s %s",
                        session.session_id,
                        row.id,
                        provider,
                        f"({model})" if model else "(its default model)",
                    )
        self.store.set_data_version(_s._CLI_SEATS_RETIRED)
