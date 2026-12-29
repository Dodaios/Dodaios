"""Prefix-dispatched lazy router mounting for fast desktop boot.

When ``WebServer(..., defer_feature_routes=True)`` builds the desktop app,
importing all ~120 feature route modules upfront takes 4–10 s (dragging in
``numpy``, ``aiosqlite``, ``BrainManager``, ``AgenticIDE``, ``Folio``,
``Missions``, ``Society``, etc.) even though only ~15 tiny routers are needed
for first paint.

This module mounts those ~15 lightweight first-paint routers eagerly (~150 ms)
and installs :class:`LazyRouterGroup` Starlette ``BaseRoute`` shims (<1 ms
total) for the remaining ~102 routers + ``/api/control/mcp`` mount:

- On first HTTP or WebSocket request matching a group's prefix, the group
  imports its route module(s) **off the event loop** via ``asyncio.to_thread``
  (serialized per group), splices the real FastAPI ``_IncludedRouter`` objects
  into ``app.router.routes`` at its slot, and dispatches the request cleanly.
- Calling ``app.openapi()`` materializes every remaining group first so OpenAPI
  and ``jarvis api`` / ``app_actions`` always observe the complete route graph.
- A gentle low-priority background pre-warmer materializes idle groups one by
  one after voice readiness so subsequent tab navigation is instant: the
  first-screen groups, then the groups this person's window asked for in
  earlier runs (``route_usage``).
- FastAPI builds a router's route table, with every response schema, at the
  first request that walks it. That happens here on the worker thread, before
  the routes are published, never on the serving loop (``_build_route_tables``).
"""

from __future__ import annotations

import asyncio
import functools
import importlib
import threading
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI
from loguru import logger
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import BaseRoute, Match, Mount
from starlette.types import Receive, Scope, Send

from . import route_usage


def _prefix_matches(path: str, prefixes: tuple[str, ...]) -> bool:
    for prefix in prefixes:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def _is_local_models_path(path: str) -> bool:
    return path.startswith("/api/providers/") and "/local-models" in path


#: How often a group's import is run when a lock cycle with another thread ended it.
_IMPORT_ATTEMPTS = 3

#: A request this long after the manager was built still belongs to the first
#: screen: the window's own start comes between the two.
_FIRST_SCREEN_WINDOW_S = 20.0

#: A path no route has. Matching it walks a router to its end, which is what
#: makes FastAPI build the route table.
_NO_SUCH_PATH = "/\x00route-table"


def _build_route_tables(entries: Sequence[BaseRoute]) -> None:
    """Make every included router build its route table now, on this thread.

    ``app.include_router`` only notes the router. The table of effective
    routes, with a compiled schema per response model, is built by the first
    ``matches`` call, which is the first request to reach the router: measured
    2026-12-15, 20 to 100 ms per router and 0.9 s over all of them, on the
    serving loop, each at the first click on its view. One call with a path
    that matches nothing builds it all; a second call took 0.1 ms.
    """
    for kind in ("http", "websocket"):
        scope: Scope = {
            "type": kind,
            "path": _NO_SUCH_PATH,
            "method": "GET",
            "root_path": "",
            "headers": [],
        }
        for entry in entries:
            entry.matches(scope)


@dataclass(frozen=True)
class _GroupSpec:
    name: str
    prefixes: tuple[str, ...]
    modules: tuple[tuple[str, str], ...]
    predicate: Callable[[str], bool] | None = None
    on_load: str | None = None
    optional: bool = False
    is_mcp_mount: bool = False
    priority: int = 10


class LazyRouterGroup(BaseRoute):
    """Starlette ``BaseRoute`` shim that imports and mounts a router group on first hit."""

    def __init__(
        self,
        spec: _GroupSpec,
        *,
        server: Any,
        app: FastAPI,
        manager: LazyRouteManager,
    ) -> None:
        self.spec = spec
        self._server = server
        self._app = app
        self._manager = manager
        self.path = spec.prefixes[0] if spec.prefixes else f"/{spec.name}"
        self.name = f"lazy:{spec.name}"
        self.methods: set[str] | None = None
        self._import_lock = threading.Lock()
        self._async_lock: asyncio.Lock | None = None
        self._async_lock_loop: asyncio.AbstractEventLoop | None = None
        self._imported: list[Any] | None = None
        self._entries: list[BaseRoute] | None = None
        self._routes: tuple[BaseRoute, ...] | None = None

    @property
    def materialized(self) -> bool:
        return self._routes is not None

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        scope_type = scope.get("type")
        if scope_type not in ("http", "websocket"):
            return Match.NONE, {}
        routes = self._routes
        if routes is not None:
            return self._match_materialized(routes, scope)
        path = scope.get("path", "")
        if self.spec.predicate is not None:
            matched = self.spec.predicate(path)
        else:
            matched = _prefix_matches(path, self.spec.prefixes)
        if matched:
            return Match.FULL, {}
        return Match.NONE, {}

    @staticmethod
    def _match_materialized(routes: Sequence[BaseRoute], scope: Scope) -> tuple[Match, Scope]:
        partial: Match = Match.NONE
        partial_scope: Scope = {}
        for route in routes:
            match, child_scope = route.matches(scope)
            if match == Match.FULL:
                return Match.FULL, child_scope
            if match == Match.PARTIAL and partial == Match.NONE:
                partial = match
                partial_scope = child_scope
        return partial, partial_scope

    def _import_once(self) -> list[Any]:
        """Import route modules & run thread-safe setup hooks (safe off-loop)."""
        with self._import_lock:
            if self._imported is not None:
                return self._imported
            # One group at a time. Two threads importing route modules that
            # reach each other's packages can each hold a module the other
            # needs; Python then ends one of the imports with an error, which
            # reached a window as a failed first-screen read (seen 2026-12-15).
            with self._manager.import_lock:
                loaded = self._import_with_retry()
            self._imported = loaded
            return loaded

    def _import_with_retry(self) -> list[Any]:
        """Import the group; an import ended by a lock cycle with another thread is run again."""
        for attempt in range(_IMPORT_ATTEMPTS):
            try:
                return self._import_modules()
            except RuntimeError as exc:
                # Threads outside this manager import too (boot stacks, ambient loops).
                if type(exc).__name__ != "_DeadlockError" or attempt == _IMPORT_ATTEMPTS - 1:
                    raise
                logger.warning(
                    "Route group {} met another thread's import; importing it again.",
                    self.spec.name,
                )
                time.sleep(0.05 * (attempt + 1))
        raise AssertionError("unreachable: the loop returns or raises")

    def _import_modules(self) -> list[Any]:
        loaded: list[Any] = []
        if self.spec.on_load is not None:
            self._manager.run_hook(self.spec.on_load, self._server, self._app)
        if self.spec.is_mcp_mount:
            mod = importlib.import_module("dodaios.ui.web.mcp_server_routes")
            loaded.append(Mount("/api/control/mcp", app=mod.build_mcp_asgi_app()))
        else:
            for mod_name, attr in self.spec.modules:
                try:
                    mod = importlib.import_module(mod_name)
                except ImportError as exc:
                    if self.spec.optional:
                        logger.warning("Optional route module {} not available: {}", mod_name, exc)
                        continue
                    raise
                loaded.append(getattr(mod, attr))
        return loaded

    def _include_loaded(self, loaded: Sequence[Any]) -> list[BaseRoute]:
        """The route entries of this group, included once and not yet published."""
        with self._manager.attach_lock:
            if self._entries is not None:
                return self._entries
            app = self._app
            new_entries: list[BaseRoute] = []
            for item in loaded:
                if isinstance(item, APIRouter):
                    before = len(app.router.routes)
                    app.include_router(item)
                    added = app.router.routes[before:]
                    del app.router.routes[before:]
                    new_entries.extend(added)
                elif isinstance(item, BaseRoute):
                    new_entries.append(item)
            self._entries = new_entries
            return new_entries

    def _publish(self, new_entries: Sequence[BaseRoute]) -> tuple[BaseRoute, ...]:
        """Splice the entries into ``app.router.routes`` at our slot."""
        with self._manager.attach_lock:
            if self._routes is not None:
                return self._routes
            app = self._app
            routes = list(app.router.routes)
            try:
                idx = routes.index(self)
            except ValueError:  # Shim already replaced; append materialized entries.
                routes.extend(new_entries)
            else:
                routes[idx : idx + 1] = new_entries
            # Atomic reference swap so in-flight Starlette iterations see a valid list.
            app.router.routes = routes
            app.openapi_schema = None
            self._routes = tuple(new_entries)
            return self._routes

    def materialize_sync(self) -> tuple[BaseRoute, ...]:
        """Synchronously import and mount this group (used by ``app.openapi()``)."""
        if self._routes is not None:
            return self._routes
        entries = self._include_loaded(self._import_once())
        _build_route_tables(entries)
        return self._publish(entries)

    def _get_async_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._async_lock is None or self._async_lock_loop is not loop:
            self._async_lock = asyncio.Lock()
            self._async_lock_loop = loop
        return self._async_lock

    async def ensure_materialized(self) -> tuple[BaseRoute, ...]:
        """Materialize off-loop on first hit; concurrent requests share one load."""
        if self._routes is not None:
            return self._routes
        async with self._get_async_lock():
            if self._routes is not None:
                return self._routes
            loaded = await asyncio.to_thread(self._import_once)
            # Noting the routers is a list append and stays on the loop, where
            # the app's route list is read; building their tables is the slow
            # part and runs on the worker before anyone can reach the entries.
            entries = self._include_loaded(loaded)
            await asyncio.to_thread(_build_route_tables, entries)
            return self._publish(entries)

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        self._manager.note_used(self.spec.name)
        routes = await self.ensure_materialized()
        partial: BaseRoute | None = None
        partial_scope: Scope | None = None
        for route in routes:
            match, child_scope = route.matches(scope)
            if match == Match.FULL:
                scope.update(child_scope)
                await route.handle(scope, receive, send)
                return
            if match == Match.PARTIAL and partial is None:
                partial = route
                partial_scope = child_scope
        if partial is not None and partial_scope is not None:
            scope.update(partial_scope)
            await partial.handle(scope, receive, send)
            return
        if scope.get("type") == "websocket":
            await send({"type": "websocket.close", "code": 1000})
            return
        response = (
            JSONResponse({"detail": "Not Found"}, status_code=404)
            if scope.get("path", "").startswith("/api")
            else PlainTextResponse("Not Found", status_code=404)
        )
        await response(scope, receive, send)


# Tiny routers actually hit during desktop first paint (~230 ms total).
_FIRST_PAINT_MODULES: tuple[tuple[str, str], ...] = (
    ("dodaios.ui.web.local_voice_routes", "router"),
    ("dodaios.ui.web.desktop_routes", "router"),
    ("dodaios.ui.web.profile_routes", "router"),
    ("dodaios.ui.web.keep_awake_routes", "router"),
    ("dodaios.ui.web.keybindings_routes", "router"),
    ("dodaios.ui.web.settings_routes", "router"),
    ("dodaios.ui.web.attention_routes", "router"),
    ("dodaios.ui.web.status_light_routes", "router"),
    ("dodaios.ui.web.onboarding_routes", "router"),
)

# All remaining feature routers grouped by disjoint static prefix (more-specific
# prefixes listed strictly ahead of broader prefixes).
_LAZY_GROUP_SPECS: tuple[_GroupSpec, ...] = (
    _GroupSpec(
        "ui-command",
        ("/api/ui/open", "/api/ui/layout"),
        (("dodaios.ui.web.ui_command_routes", "router"),),
    ),
    _GroupSpec(
        "frontier", ("/api/frontier",), (("dodaios.ui.web.frontier_routes", "router"),), priority=1
    ),
    _GroupSpec(
        "permissions",
        ("/api/permissions",),
        (("dodaios.ui.web.permissions_routes", "router"),),
        priority=2,
    ),
    _GroupSpec("pets", ("/api/pets",), (("dodaios.ui.web.pets_routes", "router"),), priority=2),
    _GroupSpec(
        "update", ("/api/update",), (("dodaios.ui.web.update_routes", "router"),), priority=2
    ),
    _GroupSpec(
        "voice-call",
        ("/api/voice",),
        (("dodaios.ui.web.voice_call_routes", "router"),),
        priority=2,
    ),
    _GroupSpec(
        "starter-plan",
        ("/api/setup",),
        (("dodaios.ui.web.starter_plan_routes", "router"),),
        priority=3,
    ),
    _GroupSpec(
        "wallpaper",
        ("/api/wallpaper",),
        (("dodaios.ui.web.wallpaper_routes", "router"),),
        priority=3,
    ),
    _GroupSpec(
        "tasks",
        ("/api/tasks",),
        (
            ("dodaios.ui.web.routine_hooks_routes", "router"),
            ("dodaios.ui.web.tasks_routes", "router"),
        ),
        priority=2,
    ),
    _GroupSpec(
        "agent-chat",
        ("/api/agent-chat",),
        (
            ("dodaios.ui.web.agent_chat_routes", "router"),
            ("dodaios.ui.web.checkpoint_routes", "router"),
            ("dodaios.ui.web.agent_chat_switch_routes", "router"),
            ("dodaios.ui.web.ritual_routes", "router"),
        ),
        on_load="agent_chat",
        priority=0,
    ),
    _GroupSpec(
        "local-models",
        (),
        (
            ("dodaios.ui.web.local_models_routes", "router"),
            ("dodaios.ui.web.local_models_assistant_routes", "router"),
        ),
        predicate=_is_local_models_path,
        priority=5,
    ),
    _GroupSpec(
        "providers",
        (
            "/api/brain",
            "/api/codex",
            "/api/computer-use",
            "/api/jarvis-agent",
            "/api/local-gpu",
            "/api/providers",
            "/api/realtime",
            "/api/secrets",
            "/api/stt",
            "/api/tts",
        ),
        (
            ("dodaios.ui.web.provider_routes", "router"),
            ("dodaios.ui.web.computer_use_routes", "router"),
        ),
        priority=1,
    ),
    _GroupSpec("chats", ("/api/chats",), (("dodaios.ui.web.chats_routes", "router"),), priority=2),
    _GroupSpec(
        "chat-library",
        ("/api/chat-library",),
        (("dodaios.ui.web.chat_library_routes", "router"),),
        priority=3,
    ),
    _GroupSpec("control-mcp", ("/api/control/mcp",), (), is_mcp_mount=True),
    _GroupSpec("control", ("/api/control",), (("dodaios.ui.web.control_routes", "router"),)),
    _GroupSpec("mcps", ("/api/mcps",), (("dodaios.ui.web.mcp_routes", "router"),)),
    _GroupSpec("tools", ("/api/tools",), (("dodaios.ui.web.tools_routes", "router"),)),
    _GroupSpec(
        "diagnostics", ("/api/diagnostics",), (("dodaios.ui.web.diagnostics_routes", "router"),)
    ),
    _GroupSpec("live", ("/api/live",), (("dodaios.ui.web.live_routes", "router"),)),
    _GroupSpec(
        "antigravity", ("/api/antigravity",), (("dodaios.ui.web.antigravity_routes", "router"),)
    ),
    _GroupSpec("claude", ("/api/claude",), (("dodaios.ui.web.claude_routes", "router"),)),
    _GroupSpec(
        "grok-build", ("/api/grok-build",), (("dodaios.ui.web.grok_build_routes", "router"),)
    ),
    _GroupSpec("devin", ("/api/devin",), (("dodaios.ui.web.devin_routes", "router"),)),
    _GroupSpec(
        "agent-accounts",
        ("/api/agent-accounts",),
        (("dodaios.ui.web.agent_accounts_routes", "router"),),
    ),
    _GroupSpec(
        "ide-browser", ("/api/ide-browser",), (("dodaios.ui.web.ide_browser_routes", "router"),)
    ),
    _GroupSpec("soul", ("/api/soul",), (("dodaios.ui.web.soul_routes", "router"),)),
    _GroupSpec("self-mod", ("/api/self-mod",), (("dodaios.ui.web.self_mod_routes", "router"),)),
    _GroupSpec("skills", ("/api/skills",), (("dodaios.ui.web.skills_routes", "router"),)),
    _GroupSpec("docs", ("/api/docs",), (("dodaios.ui.web.docs_routes", "router"),)),
    _GroupSpec("clis", ("/api/clis",), (("dodaios.ui.web.cli_routes", "router"),), on_load="clis"),
    _GroupSpec("costs", ("/api/costs",), (("dodaios.ui.web.costs_routes", "router"),)),
    _GroupSpec("traces", ("/api/traces",), (("dodaios.ui.web.traces_routes", "router"),)),
    _GroupSpec("commands", ("/api/commands",), (("dodaios.ui.web.commands_routes", "router"),)),
    _GroupSpec("friends", ("/api/friends",), (("dodaios.ui.web.friends_routes", "router"),)),
    _GroupSpec(
        "marketplace-publish",
        ("/api/marketplace/publish",),
        (("dodaios.ui.web.marketplace_publish_routes", "router"),),
    ),
    _GroupSpec(
        "marketplace",
        ("/api/marketplace",),
        (("dodaios.ui.web.marketplace_routes", "router"),),
        on_load="marketplace",
    ),
    _GroupSpec(
        "custom-apis", ("/api/custom-apis",), (("dodaios.ui.web.custom_api_routes", "router"),)
    ),
    _GroupSpec(
        "telephony",
        ("/api/telephony",),
        (("dodaios.ui.web.telephony_routes", "router"),),
        on_load="telephony",
    ),
    _GroupSpec(
        "browser-voice",
        ("/ws/audio", "/ws/realtime-transport"),
        (("dodaios.browser_voice.route", "router"),),
        priority=4,
    ),
    _GroupSpec(
        "sub-agents",
        ("/api/sub-agents",),
        (("dodaios.ui.web.sub_agents_routes", "router"),),
        on_load="sub_agents",
    ),
    _GroupSpec(
        "outputs", ("/api/outputs",), (("dodaios.ui.web.outputs_routes", "router"),), priority=2
    ),
    _GroupSpec("downloads", ("/api/downloads",), (("dodaios.ui.web.downloads_routes", "router"),)),
    _GroupSpec("clipboard", ("/api/clipboard",), (("dodaios.ui.web.clipboard_routes", "router"),)),
    _GroupSpec("link-icon", ("/api/link-icon",), (("dodaios.ui.web.link_icon_routes", "router"),)),
    _GroupSpec("socials", ("/api/socials",), (("dodaios.ui.web.socials_routes", "router"),)),
    _GroupSpec("feedback", ("/api/feedback",), (("dodaios.ui.web.feedback_routes", "router"),)),
    _GroupSpec("workspace", ("/api/workspace",), (("dodaios.ui.web.workspace_routes", "router"),)),
    _GroupSpec(
        "workspace-clis",
        ("/api/workspace-clis",),
        (("dodaios.ui.web.workspace_clis_routes", "router"),),
    ),
    _GroupSpec(
        "agentic-ide-browser",
        ("/api/agentic-ide/browser",),
        (("dodaios.ui.web.browser_import_routes", "router"),),
    ),
    _GroupSpec(
        "agentic-ide-control-plane",
        ("/api/agentic-ide/control-plane",),
        (("dodaios.ui.web.control_plane_mcp_routes", "router"),),
    ),
    _GroupSpec(
        "agentic-ide-git",
        ("/api/agentic-ide/git",),
        (
            ("dodaios.ui.web.agentic_ide_scm_routes", "router"),
            ("dodaios.ui.web.agentic_ide_git_routes", "router"),
            ("dodaios.ui.web.code_review_routes", "router"),
        ),
    ),
    _GroupSpec(
        "agentic-ide-resources",
        ("/api/agentic-ide/resources",),
        (("dodaios.ui.web.agentic_ide_resources_routes", "router"),),
    ),
    _GroupSpec(
        "agentic-ide-debug",
        ("/api/agentic-ide/debug",),
        (("dodaios.ui.web.agentic_ide_debug_routes", "router"),),
    ),
    _GroupSpec(
        "agentic-ide-skills",
        ("/api/agentic-ide/skills",),
        (("dodaios.ui.web.ide_skills_routes", "router"),),
    ),
    _GroupSpec(
        "agentic-ide",
        ("/api/agentic-ide",),
        (
            ("dodaios.ui.web.agentic_ide_view_routes", "router"),
            ("dodaios.ui.web.agentic_ide_routes", "router"),
        ),
        on_load="agentic_ide",
    ),
    _GroupSpec(
        "team-threads",
        ("/api/team-threads",),
        (("dodaios.ui.web.team_thread_routes", "router"),),
    ),
    _GroupSpec(
        "self-build", ("/api/self-build",), (("dodaios.ui.web.self_build_routes", "router"),)
    ),
    _GroupSpec(
        "self-change", ("/api/self-change",), (("dodaios.ui.web.self_change_routes", "router"),)
    ),
    _GroupSpec(
        "self-improvement",
        ("/api/self-improvement",),
        (("dodaios.ui.web.self_improvement_routes", "router"),),
    ),
    _GroupSpec("folio", ("/api/folio",), (("dodaios.ui.web.folio_routes", "router"),)),
    _GroupSpec(
        "learning-book",
        ("/api/learning-book",),
        (("dodaios.ui.web.learning_book_routes", "router"),),
    ),
    _GroupSpec("contacts", ("/api/contacts",), (("dodaios.ui.web.contacts_routes", "router"),)),
    _GroupSpec(
        "computers-pairing",
        ("/api/computers/pairing",),
        (("dodaios.ui.web.server_pairing_routes", "router"),),
    ),
    _GroupSpec("computers", ("/api/computers",), (("dodaios.ui.web.computers_routes", "router"),)),
    _GroupSpec(
        "environments",
        ("/api/environments",),
        (("dodaios.ui.web.environments_routes", "router"),),
    ),
    _GroupSpec("mobile", ("/api/mobile", "/m"), (("dodaios.ui.web.mobile_routes", "router"),)),
    _GroupSpec(
        "looks",
        ("/api/looks", "/looks-frame"),
        (
            ("dodaios.ui.web.looks_routes", "router"),
            ("dodaios.ui.web.looks_routes", "frame_router"),
        ),
    ),
    _GroupSpec("designs", ("/api/designs",), (("dodaios.ui.web.designs_routes", "router"),)),
    _GroupSpec(
        "dictionary", ("/api/dictionary",), (("dodaios.ui.web.dictionary_routes", "router"),)
    ),
    _GroupSpec("dictation", ("/api/dictation",), (("dodaios.ui.web.dictation_routes", "router"),)),
    _GroupSpec("workflows", ("/api/workflows",), (("dodaios.ui.web.workflows_routes", "router"),)),
    _GroupSpec(
        "board",
        ("/api/board",),
        (
            ("dodaios.ui.web.board_routes", "router"),
            ("dodaios.ui.web.board_routes", "board_router"),
        ),
        on_load="board",
    ),
    _GroupSpec(
        "remote-tunnel",
        ("/api/remote-tunnel",),
        (("dodaios.ui.web.remote_tunnel_routes", "router"),),
    ),
    _GroupSpec(
        "screen-context",
        ("/api/screen-context",),
        (("dodaios.ui.web.screen_context_routes", "router"),),
    ),
    _GroupSpec(
        "app-actions", ("/api/app-actions",), (("dodaios.ui.web.app_actions_routes", "router"),)
    ),
    _GroupSpec("appshot", ("/api/appshot",), (("dodaios.ui.web.appshot_routes", "router"),)),
    _GroupSpec("sessions", ("/api/sessions",), (("dodaios.ui.web.sessions_routes", "router"),)),
    _GroupSpec(
        "runs",
        ("/api/runs",),
        (
            ("dodaios.runs.routes", "router"),
            ("dodaios.runs.runs_ws", "router"),
        ),
    ),
    _GroupSpec(
        "agent-server",
        ("/api/agent-server",),
        (("dodaios.ui.web.agent_server_routes", "router"),),
    ),
    _GroupSpec(
        "society",
        ("/api/society",),
        (
            ("dodaios.ui.web.society_routes", "router"),
            ("dodaios.ui.web.society_browser_routes", "router"),
            ("dodaios.ui.web.browser_profile_routes", "router"),
        ),
    ),
    _GroupSpec(
        "agent-runtimes",
        ("/api/agent-runtimes",),
        (("dodaios.ui.web.agent_runtime_routes", "router"),),
    ),
    _GroupSpec(
        "runtime-gateway",
        ("/api/runtime-gateway/v1",),
        (("dodaios.ui.web.runtime_gateway_routes", "router"),),
    ),
    _GroupSpec("drop", ("/api/chat",), (("dodaios.ui.web.drop_routes", "router"),)),
    _GroupSpec(
        "missions",
        ("/api/missions",),
        (
            ("dodaios.ui.web.missions_auth", "router"),
            ("dodaios.ui.web.missions_routes", "router"),
            ("dodaios.ui.web.missions_ws_routes", "router"),
        ),
        on_load="missions",
        priority=4,
    ),
    _GroupSpec(
        "mission-billing",
        ("/api/mission-billing",),
        (("dodaios.ui.web.mission_billing_routes", "router"),),
    ),
    _GroupSpec(
        "personal-memory",
        ("/api/memory/vault",),
        (("dodaios.ui.web.personal_memory_routes", "router"),),
    ),
    _GroupSpec(
        "living-pages",
        ("/api/living-pages",),
        (("dodaios.ui.web.living_pages_routes", "router"),),
    ),
    _GroupSpec(
        "nodes",
        ("/api/nodes", "/clip-media"),
        (
            ("dodaios.ui.web.nodes_routes", "router"),
            ("dodaios.ui.web.clip_routes", "router"),
        ),
    ),
    _GroupSpec("notify", ("/api/notify",), (("dodaios.ui.web.notify_routes", "router"),)),
    _GroupSpec(
        "slack-channel",
        ("/api/channels/slack",),
        (("dodaios.ui.web.slack_channel_routes", "router"),),
    ),
    _GroupSpec("trust", ("/api/trust",), (("dodaios.ui.web.trust_routes", "router"),)),
    _GroupSpec(
        "api-v1",
        ("/api/v1",),
        (("dodaios.api_v1.routes", "router"),),
        on_load="api_v1",
        priority=2,
    ),
)


class LazyRouteManager:
    """Owns all :class:`LazyRouterGroup` instances, OpenAPI hook, and gentle pre-warmer."""

    def __init__(self, server: Any, app: FastAPI, *, usage_dir: Path | None = None) -> None:
        self._server = server
        self._app = app
        self.attach_lock = threading.Lock()
        #: Held while a group's modules are imported: one group at a time.
        self.import_lock = threading.Lock()
        self._hook_lock = threading.Lock()
        self._hooks_done: set[str] = set()
        self.groups: list[LazyRouterGroup] = []
        # Groups a request asked for (``route_usage``). ``None``: nothing is kept.
        self._usage_dir = usage_dir
        self._created = time.monotonic()
        self._first_screen: dict[str, None] = {}
        self._later: dict[str, None] = {}
        self._usage_loaded = False
        self._usage_save: asyncio.TimerHandle | None = None
        self._usage_writes: set[asyncio.Task[None]] = set()
        #: Awaited before each group a pre-warm imports; returns when the app
        #: is not answering a request, or after a bounded wait. ``None``: no wait.
        self.requests_first: Callable[[], Awaitable[None]] | None = None

    def note_used(self, name: str) -> None:
        """A request reached the lazy shim of ``name``. Called on the serving loop."""
        if self._usage_dir is None or name in self._first_screen or name in self._later:
            return
        if time.monotonic() - self._created <= _FIRST_SCREEN_WINDOW_S:
            self._first_screen[name] = None
        else:
            self._later[name] = None
        if self._usage_save is None:
            # One write for the burst of first requests of a start.
            self._usage_save = asyncio.get_running_loop().call_later(2.0, self._save_usage)

    def _usage(self) -> route_usage.Usage:
        known = {group.spec.name for group in self.groups}
        return route_usage.Usage(
            first_screen=tuple(name for name in self._first_screen if name in known),
            later=tuple(
                name for name in self._later if name in known and name not in self._first_screen
            ),
        )

    def _save_usage(self) -> None:
        self._usage_save = None
        if self._usage_dir is None:
            return
        task = asyncio.get_running_loop().create_task(self._write_usage(), name="route-usage")
        self._usage_writes.add(task)
        task.add_done_callback(self._usage_writes.discard)

    async def _write_usage(self) -> None:
        """Read and write on a worker; the lists themselves change on the loop only.

        What earlier runs noted is kept: a warmed group is not asked for
        through its shim again, so this run cannot confirm it.
        """
        folder = self._usage_dir
        if folder is None:
            return
        usage = await self._noted()
        await asyncio.to_thread(route_usage.save, folder, usage)

    def _adopt(self, earlier: route_usage.Usage) -> None:
        for name in earlier.first_screen:
            self._later.pop(name, None)
            self._first_screen.setdefault(name, None)
        for name in earlier.later:
            if name not in self._first_screen:
                self._later.setdefault(name, None)
        self._usage_loaded = True

    async def _noted(self) -> route_usage.Usage:
        folder = self._usage_dir
        if folder is None:
            return route_usage.Usage()
        if not self._usage_loaded:
            self._adopt(await asyncio.to_thread(route_usage.load, folder))
        return self._usage()

    def _groups(self, names: Sequence[str]) -> list[LazyRouterGroup]:
        wanted = set(names)
        return sorted(
            (g for g in self.groups if g.spec.name in wanted), key=lambda g: g.spec.priority
        )

    async def _materialize(self, groups: Sequence[LazyRouterGroup], *, pause_s: float) -> None:
        for group in groups:
            if group.materialized:
                continue
            if self.requests_first is not None:
                # An import holds the lock an answer needs: the window goes first.
                await self.requests_first()
            if group.materialized:
                continue
            try:
                await group.ensure_materialized()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001  # broad-except: background prewarm boundary
                logger.opt(exception=exc).warning(
                    "Background lazy-route pre-warm failed for {}", group.spec.name
                )
            if pause_s:
                await asyncio.sleep(pause_s)

    async def prewarm_first_screen(self) -> None:
        """Import what the first screen asked for in earlier starts, now, one by one.

        Started the moment the app can answer. Not gated on the wake model and
        not paced: the window is about to ask for exactly these, and a request
        that arrives first simply waits for the import already running.
        """
        usage = await self._noted()
        await self._materialize(self._groups(usage.first_screen), pause_s=0.0)

    def run_hook(self, name: str, server: Any, app: FastAPI) -> None:
        with self._hook_lock:
            if name in self._hooks_done:
                return
            self._hooks_done.add(name)
        ran = False
        try:
            _run_group_hook(name, server, app)
            ran = True
        finally:
            if not ran:
                # Not done after all: the import that runs again must run the hook again.
                with self._hook_lock:
                    self._hooks_done.discard(name)

    def materialize_all_sync(self) -> None:
        for group in self.groups:
            if not group.materialized:
                group.materialize_sync()

    async def prewarm_background(self) -> None:
        """Gently materialize the route groups this window will ask for later.

        First the priority <= 2 groups (first-screen chat, providers, pets,
        tasks, updates, voice-call), then the groups a later click asked for in
        earlier runs, so the views this person opens answer the first click of
        every start. Groups nobody asked for stay lazy: loading all of them was
        measured at 3.4 s of imports and about 110 MB (2026-12-15).

        Each group is one item of the boot queue (ADR-0049): after the
        wake-model gate, one at a time with gaps, behind the window's requests
        and behind the brain. A group the window asks for first is imported
        on demand and its queued item finds nothing left to do.
        """
        from dodaios.core import boot_queue

        ordered = sorted(
            (g for g in self.groups if g.spec.priority <= 2),
            key=lambda g: g.spec.priority,
        )
        usage = await self._noted()
        noted = self._groups((*usage.first_screen, *usage.later))
        ordered.extend(g for g in noted if g not in ordered)
        for group in ordered:
            if group.materialized:
                continue
            await boot_queue.run(
                f"routes:{group.spec.name}",
                functools.partial(self._materialize, [group], pause_s=0.0),
            )


def _run_group_hook(name: str, server: Any, app: FastAPI) -> None:
    if name == "agent_chat":
        from dodaios.agent_chat.tasks import run_subscription_task
        from dodaios.core.task_agent import register_runner

        register_runner(run_subscription_task)
    elif name == "agentic_ide":
        from dodaios.agentic_ide import notifications as ide_notifications

        ide_notifications.set_publisher(server.bus.publish)
    elif name == "telephony":
        if getattr(app.state, "telephony_manager", None) is None:
            from dodaios.telephony.status import TelephonyManager

            app.state.telephony_manager = TelephonyManager()
    elif name == "sub_agents":
        if getattr(app.state, "sub_agent_registry", None) is None:
            try:
                from dodaios.agents import JarvisAgentRegistry

                reg = JarvisAgentRegistry(bus=server.bus)
                reg.attach()
                app.state.sub_agent_registry = reg
            except Exception as exc:  # noqa: BLE001  # broad-except: optional sub-agent registry
                logger.opt(exception=exc).warning("JarvisAgentRegistry lazy setup failed")
    elif name == "board":
        if getattr(app.state, "board_store", None) is None:
            server._setup_board(app)
    elif name == "missions":
        if getattr(app.state, "missions_ws_manager", None) is None:
            from dodaios.ui.web.missions_ws_routes import ConnectionManager

            app.state.missions_ws_manager = ConnectionManager()
    elif name == "clis":
        server._ensure_cli_registry(app)
    elif name == "marketplace":
        server._ensure_plugin_registry(app)
    elif name == "api_v1":
        from dodaios.api_v1 import bind_app as _bind_api_v1_app

        _bind_api_v1_app(app)


def _seed_app_state_defaults(server: Any, app: FastAPI) -> None:
    """Install documented None/factory placeholders so routes degrade cleanly until warmed."""
    app.state.sub_agent_registry = None
    app.state.friend_registry = None
    app.state.channel_manager = None
    app.state.channel_chat_bridge = None
    app.state.telephony_manager = None
    app.state.team_threads = None
    app.state.self_build = None
    app.state.self_change = None
    app.state.self_improvement = None
    app.state.folio = None
    app.state.society = None
    app.state.society_factory = server._build_society_runtime
    app.state.session_store = None
    app.state.mission_manager = None
    app.state.kontrollierer = None
    app.state.mission_tool_approvals = server._mission_tool_approvals
    app.state.missions_ws_manager = None
    app.state.agent_chat = None
    app.state.agent_chat_factory = server._build_agent_chat_service
    app.state.agent_chat_db = (
        Path(getattr(getattr(server.cfg, "memory", None), "data_dir", None) or "data")
        / "agent_chat.db"
    )
    app.state.board_aggregator = None
    app.state.board_store = None
    app.state.board_insights = None
    app.state.achievement_evaluator = None
    app.state.bio_generator = None
    app.state.bio_store = None
    app.state.preview_registry = None
    try:
        from dodaios.brain.factory import set_society_factory

        set_society_factory(server._build_society_runtime)
    except Exception as exc:  # noqa: BLE001  # broad-except: optional brain factory hook
        logger.opt(exception=exc).debug("set_society_factory deferred: {}", exc)


def _usage_dir() -> Path:
    from dodaios.core.config import DATA_DIR

    return DATA_DIR / "state"


def install_lazy_feature_routes(server: Any, app: FastAPI) -> LazyRouteManager:
    """Mount lightweight first-paint routers + lazy prefix shims for desktop boot."""
    _seed_app_state_defaults(server, app)
    for mod_name, attr in _FIRST_PAINT_MODULES:
        mod = importlib.import_module(mod_name)
        app.include_router(getattr(mod, attr))

    manager = LazyRouteManager(server, app, usage_dir=_usage_dir())
    for spec in _LAZY_GROUP_SPECS:
        group = LazyRouterGroup(spec, server=server, app=app, manager=manager)
        manager.groups.append(group)
        app.router.routes.append(group)

    # OpenAPI contract: materialize every remaining lazy router on demand so
    # ``/api/openapi.json``, ``jarvis api``, and ``app_actions`` see all paths.
    orig_openapi = app.openapi

    def _openapi_with_lazy() -> dict[str, Any]:
        manager.materialize_all_sync()
        return orig_openapi()

    app.openapi = _openapi_with_lazy  # type: ignore[method-assign]
    server._lazy_route_manager = manager
    server._register_static_or_spa(app)
    # The routers mounted eagerly above get their tables here, on the setup
    # worker, before the app is published. Otherwise the first request builds
    # them on the serving loop, and the first request is the window's document:
    # it matches no API route, so it walks every router to the end.
    _build_route_tables([r for r in app.router.routes if not isinstance(r, LazyRouterGroup)])
    return manager
