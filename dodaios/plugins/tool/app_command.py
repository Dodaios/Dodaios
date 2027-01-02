"""Registry command tools — one flat tool per Command-Registry entry.

Virtual loader (the ``cli-tools`` pattern): the ``app-command`` entry point
expands into ONE tool per curated command in ``dodaios/commands/registry.py``
— ``brain-switch``, ``provider-test``, ``wake-word-set``, … — each with the
command's own flat JSON schema.

Why flat tools and not one umbrella tool with a nested ``command_id``+
``args`` interface: the umbrella design was tried first and failed live
(forensic 2026-07-11 11:38): the router LLM read the command list in the
umbrella's description and called ``provider-test`` AS A TOOL NAME —
"tool 'provider-test' not in the router tool set" — spoken error. Flash-class
routers handle many small flat schemas far better than one nested dispatch
schema, and the repo already loads CLI/MCP tools exactly this way.

Every tool still validates its arguments against the registry schema BEFORE
anything is sent, and executes through the SAME already-mounted REST endpoint
the desktop UI uses (in-process ASGI transport — full route validation, no
TCP). The readback is composed from the SERVER RESPONSE (echo-verify), never
from the model's intent. Dangerous registry commands carry risk tier ``ask``
(ToolExecutor two-turn voice confirmation); the rest run at ``monitor``.

Security: the registry contains no raw-secret writes (AP-2) and no spawn
commands (mission dispatch stays with spawn-worker, AP-5/AP-14). Only entries
with an explicit ``worker_allowed`` grant may enter a mission-scoped broker;
configuration mutation and dangerous commands remain supervisor-only.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from dodaios.core.protocols import ToolResult

log = logging.getLogger(__name__)

_TYPE_CHECKS: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "boolean": bool,
    "number": (int, float),
    "integer": int,
    "object": dict,
}


def _with_defaults(schema: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    """``args`` plus every schema default the caller left out.

    A ``default`` in a tool schema is a promise made to the model. It reads
    "compose — rewrite the instruction into a briefed task, default true",
    leaves the argument out because that is what a default is FOR, and expects
    the documented behaviour. Nothing kept that promise: the arguments went to
    the endpoint exactly as the model sent them, and the endpoint then applied
    ITS own default — which is chosen for the surface that calls it directly,
    not for the model reading the registry.

    Measured live 2026-07-27 18:47: ``agentic-ide-prompt`` declares
    ``compose: true`` while ``PromptRequest.compose`` defaults to False for the
    typed prompt bar, which sends what someone wrote by hand and must not have
    it rewritten. So every spoken instruction the router forwarded was typed
    into the coding agent verbatim — a one-line paraphrase where a briefed task
    with the workspace's files attached was the entire point of that path. The
    same shape sits behind every other default in the registry, so this is
    fixed once, here, rather than per command.
    """
    props = (schema or {}).get("properties", {})
    if not isinstance(props, dict):
        return dict(args)
    filled = dict(args)
    for key, spec in props.items():
        if key in filled or not isinstance(spec, dict) or "default" not in spec:
            continue
        filled[key] = spec["default"]
    return filled


def _validate_args(schema: dict[str, Any], args: dict[str, Any]) -> list[str]:
    """Minimal, dependency-free JSON-schema check: unknown keys, required,
    enum membership, primitive types, string length, numeric range."""
    props = schema.get("properties", {}) if schema else {}
    errors: list[str] = []
    for key in args:
        if key not in props:
            errors.append(f"unknown argument {key!r} (valid: {sorted(props)})")
    for req in schema.get("required", []) if schema else []:
        if req not in args:
            errors.append(f"missing required argument {req!r}")
    for key, value in args.items():
        spec = props.get(key)
        if spec is None:
            continue
        enum = spec.get("enum")
        if enum and value not in enum:
            errors.append(f"{key!r} must be one of {enum}, got {value!r}")
        expected = _TYPE_CHECKS.get(spec.get("type", ""))
        if expected is not None:
            ok = isinstance(value, expected)
            # bool is an int subclass — do not let True pass as a number.
            if spec.get("type") in ("number", "integer") and isinstance(value, bool):
                ok = False
            if not ok:
                errors.append(f"{key!r} must be a {spec['type']}, got {type(value).__name__}")
                continue
        if isinstance(value, str):
            if "minLength" in spec and len(value) < spec["minLength"]:
                errors.append(f"{key!r} is too short (min {spec['minLength']})")
            if "maxLength" in spec and len(value) > spec["maxLength"]:
                errors.append(f"{key!r} is too long (max {spec['maxLength']})")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in spec and value < spec["minimum"]:
                errors.append(f"{key!r} must be >= {spec['minimum']}")
            if "maximum" in spec and value > spec["maximum"]:
                errors.append(f"{key!r} must be <= {spec['maximum']}")
    return errors


#: Response keys carrying a FULL app-state snapshot. Mutating routes return one
#: so an open UI can re-render without a second fetch — but a language model
#: needs what CHANGED, not the snapshot. Measured: one Agentic-IDE spawn answers
#: with ~25 000 characters of workspace state (every pane, its transcript, the
#: project's skills and subagents), so three calls in a turn bury the actual
#: result and the reply the model has to act on. A live session on 2026-07-27
#: spent 58 000 input tokens on one turn that way and lost track of the pane it
#: had just opened. Callers that genuinely want the snapshot have a dedicated
#: status command.
_SNAPSHOT_KEYS = frozenset({"state"})


def _without_snapshots(data: Any) -> Any:
    """The server's response minus any full-state snapshot it echoed back.

    Only a nested body is ever a snapshot. ``state`` is also what several
    routes call their one-word verdict — a marketplace install answers
    ``state: "installed"`` / ``"not_connected"`` — and dropping THAT took the
    result out of the very payload the model is told to report from. Trimming
    on the value's shape keeps the 25 000-character workspace dumps out while
    letting a plain word through.
    """
    if not isinstance(data, dict):
        return data
    trimmed = {
        key: value
        for key, value in data.items()
        if key not in _SNAPSHOT_KEYS or not isinstance(value, (dict, list))
    }
    if trimmed.keys() <= {"ok"}:
        # The snapshot WAS the answer; trimming it would return nothing at all.
        return data
    return trimmed


def _summarize(title: str, data: Any) -> str:
    """One honest sentence from the server's actual response payload."""
    if isinstance(data, dict):
        # Provider-switch family: name the real old -> new transition.
        new = data.get("active") or data.get("new_provider")
        if new:
            old = data.get("old_provider")
            summary = (
                f"{title}: {old} -> {new}." if old and old != new
                else f"{title}: now {new}."
            )
            if data.get("requires_restart") or data.get("restart_required"):
                summary += " Takes effect after the next restart."
            elif data.get("persisted") is False:
                summary += " Applied live only (not persisted to disk)."
            return summary
        if data.get("requires_restart") or data.get("restart_required"):
            return f"{title} done — takes effect after the next restart."
    return f"{title} succeeded."


def _apply_visible_terminal_context(
    command_id: str, args: dict[str, Any], ctx: Any
) -> dict[str, Any]:
    """Correct a model's stale pane guess from the user's deictic wording.

    Realtime models can call registry tools directly, before the manager's
    deterministic Agentic-IDE path runs. The execution context still carries
    the exact user utterance, so "the terminal here" can be resolved from the
    UI's current chat stage even if prior conversation made the model pass T1.
    """
    expected_kind = {
        "agentic-ide-prompt": "prompt",
        "agentic-ide-terminal-report": "report",
    }.get(command_id)
    utterance = str(getattr(ctx, "user_utterance", "") or "")
    if expected_kind is None or not utterance:
        return args
    try:
        from dodaios.agentic_ide import intent as ide_intent
        from dodaios.agentic_ide.session import get_registry

        session = get_registry().session
        current = session.contextual_terminal() if session is not None else None
        if session is None or current is None:
            return args
        found = ide_intent.detect_visible(
            utterance,
            terminal=current.name,
            names=[term.name for term in session.terminals],
        )
        if found is None or found.kind != expected_kind:
            return args
        corrected = dict(args)
        corrected["name"] = current.name
        return corrected
    except Exception:  # broad-except: context is a correction, never a blocker
        log.debug(
            "_apply_visible_terminal_context: context is a correction, never a blocker",
            exc_info=True,
        )
        return args


class _Runtime:
    """Shared execution plumbing: resolve the live app + control key once."""

    def __init__(
        self,
        app_resolver: Any | None = None,
        control_key_resolver: Any | None = None,
        transport: Any | None = None,
        config_resolver: Any | None = None,
        fixed_routes: bool = False,
    ) -> None:
        #: The tool only calls its own routes, not one the model picks (``core.app_call``).
        self._fixed_routes = fixed_routes
        # Lazy resolvers (spawn-worker pattern): the FastAPI app is built after
        # the brain, so it must be looked up at execute time, not now.
        self._app_resolver = app_resolver
        self._control_key_resolver = control_key_resolver
        self._transport = transport
        # Same lazy shape for the capability gate. Left unset it reads the live
        # config off the running app, which is what makes a mode toggled during
        # a session take effect; a caller that supplies one gets a deterministic
        # answer without a running app.
        self._config_resolver = config_resolver

    def config(self) -> Any | None:
        return self._config_resolver() if self._config_resolver is not None else None

    def resolve_transport(self) -> Any | None:
        if self._transport is not None:
            return self._transport
        from dodaios.core import runtime_refs

        app = (
            self._app_resolver() if self._app_resolver is not None
            else runtime_refs.get_web_app()
        )
        if app is None:
            return None
        import httpx

        from dodaios.core.app_call import from_a_tool

        return httpx.ASGITransport(app=from_a_tool(app, fixed=self._fixed_routes))

    def control_key(self) -> str | None:
        if self._control_key_resolver is not None:
            return self._control_key_resolver()
        try:
            from dodaios.core import control_key

            return control_key.get_control_key()
        except Exception:  # broad-except: most routes need no auth; degrade
            log.debug("control_key: most routes need no auth; degrade", exc_info=True)
            return None


def request_headers(runtime: Any) -> dict[str, str]:
    """What an in-process call of the assistant tells the app about its caller."""
    from dodaios.agent_chat.dodaios_harness import HEADER_NAME
    from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
    from dodaios.society.inherit import calling_chat
    from dodaios.tasks.context import CLIENT_TIMEZONE_HEADER, turn_timezone

    headers = {ASSISTANT_CALL_HEADER: "1"}
    key = runtime.control_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    zone = turn_timezone()
    if zone:
        headers[CLIENT_TIMEZONE_HEADER] = zone
    session_id = calling_chat()
    if session_id:
        headers[HEADER_NAME] = session_id
    return headers


def _remember(command_id: str, outcome: str, detail: str) -> None:
    """Show the command on the Jarvis-actions page's recent list."""
    try:
        from dodaios.app_actions import history

        history.record(command_id, outcome, detail, via="app-command")
    except Exception:  # broad-except: the log is advisory; the command's result stands
        log.warning("app-actions history unavailable", exc_info=True)


# Dangerous commands whose argument names the one destructive form. The
# others are what the user just ordered and run without a second spoken yes
# (live 2026-10-01: "test-run the routine" was asked back twice).
_ONLY_ASKS_FOR: dict[str, tuple[str, frozenset[str]]] = {
    "society-routine-operation": ("operation", frozenset({"delete"})),
}


#: Commands that type into a running terminal: they ask where ``workspace-orchestrate`` does.
_TYPES_INTO_TERMINALS: frozenset[str] = frozenset({"agentic-ide-prompt", "agentic-ide-fanout"})


class RegistryCommandTool:
    """One registry command as a flat, schema-validated brain tool."""

    policy_reads_catalog = True

    def __init__(self, command: Any, runtime: _Runtime) -> None:
        self._cmd = command
        self._runtime = runtime
        self.name: str = command.id
        self.risk_tier: str = "ask" if command.dangerous else "monitor"
        #: A plain read; anything else stays undeclared (``safety.reversibility``).
        self.reversibility = (
            "reversible" if command.method.upper() == "GET" and not command.dangerous else None
        )
        narrowed = _ONLY_ASKS_FOR.get(command.id)
        note = (
            f" Where the chat asks, the user confirms first when {narrowed[0]} is "
            f"{' or '.join(sorted(narrowed[1]))}."
            if command.dangerous and narrowed
            else " Where the chat asks, the user confirms first."
            if command.dangerous else ""
        )
        self.description: str = f"{command.description}{note}"
        self.schema: dict[str, Any] = command.params or {
            "type": "object", "properties": {},
        }

    def risk_tier_for_args(self, args: dict[str, Any]) -> str:
        """The person's Jarvis-actions choice for this command's endpoint wins
        over the registry's own tier; without one the registry tier stands."""
        from dodaios.app_actions.catalog import live_catalog, live_pointers
        from dodaios.app_actions.policy import effective_tier, load_policy

        base = self.risk_tier
        narrowed = _ONLY_ASKS_FOR.get(self.name)
        if narrowed and str((args or {}).get(narrowed[0]) or "") not in narrowed[1]:
            base = "monitor"
        if self.name in _TYPES_INTO_TERMINALS:
            from dodaios.agentic_ide.pane_launch import asked_about

            base = "ask" if asked_about(self.name, args or {}) else base
        policy = load_policy()
        if not policy:
            return base
        method = self._cmd.method.upper()
        # Also an endpoint offered through this command alone keeps the choice.
        entries: list[Any] = [*live_catalog().values(), *live_pointers().values()]
        for entry in entries:
            if entry.method == method and entry.path == self._cmd.path:
                if entry.id not in policy:
                    return base
                tier = effective_tier(entry, policy)
                if tier == "block":
                    from dodaios.app_actions import history

                    history.record(
                        entry.id, "blocked", "Blocked by the action policy", via=self.name
                    )
                return tier
        return base

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        cmd = self._cmd
        given = _with_defaults(cmd.params, args or {})
        cmd_args = _apply_visible_terminal_context(cmd.id, given, ctx)
        problems = _validate_args(cmd.params, cmd_args)
        if problems:
            return ToolResult(
                success=False,
                output={"command_id": cmd.id, "args": cmd_args},
                error=(
                    f"Invalid arguments for {cmd.id}: " + "; ".join(problems)
                    + ". Nothing was executed."
                ),
            )

        # An allow rule is read before the tier, so a block is checked here too.
        tier = await asyncio.to_thread(self.risk_tier_for_args, cmd_args)
        if tier == "block":
            return ToolResult(
                success=False, output=None, error="The user blocked this action for Dodaios."
            )
        if tier == "ask" and cmd_args != given:
            from dodaios.agentic_ide.pane_launch import ask_by_name

            if said := ask_by_name(cmd_args["name"], getattr(ctx, "config", None)):
                return ToolResult(False, None, said)
        from dodaios.app_actions.catalog import fill_path

        payload = dict(cmd_args)
        try:
            url_path = fill_path(
                cmd.method, cmd.path, {name: payload.pop(name) for name in cmd.path_params}
            )
        except ValueError as exc:
            # The refusal is the command's answer; nothing was sent.
            return ToolResult(
                success=False, output={"command_id": cmd.id, "args": cmd_args}, error=str(exc)
            )

        transport = self._runtime.resolve_transport()
        if transport is None:
            return ToolResult(
                success=False, output=None,
                error=(
                    "The app server is not available in this runtime — use "
                    "the desktop UI or the jarvis CLI instead."
                ),
            )

        import httpx

        headers = request_headers(self._runtime)
        try:
            async with httpx.AsyncClient(
                # The request stays in-process through ASGITransport. Use a
                # canonical loopback authority so the global Host guard applies
                # the same policy as every other trusted local control client.
                transport=transport, base_url="http://127.0.0.1",
                headers=headers, timeout=30.0,
            ) as client:
                if cmd.method.upper() == "GET":
                    resp = await client.get(url_path, params=payload or None)
                else:
                    resp = await client.request(
                        cmd.method.upper(), url_path, json=payload or {}
                    )
        except httpx.HTTPError as exc:
            return ToolResult(
                success=False, output={"command_id": cmd.id},
                error=f"{cmd.title} failed: transport error: {exc}",
            )

        try:
            data = resp.json() if resp.content else None
        except ValueError:
            data = resp.text

        if resp.status_code >= 400:
            detail = data.get("detail", data) if isinstance(data, dict) else data
            # The app's own validation message, so a refused voice command is
            # diagnosable after the fact (it is not a provider error body).
            log.info(
                "app command %s refused: HTTP %s %s",
                cmd.id, resp.status_code, str(detail)[:500],
            )
            from dodaios.app_actions.history import refusal

            _remember(cmd.id, "failed", refusal(resp.status_code, detail))
            return ToolResult(
                success=False,
                output={"command_id": cmd.id, "status": resp.status_code},
                error=f"{cmd.title} failed: HTTP {resp.status_code}: {detail}",
            )

        _remember(cmd.id, "ran", cmd.title)
        return ToolResult(
            success=True,
            output={
                "command_id": cmd.id,
                "summary": _summarize(cmd.title, data),
                "response": _without_snapshots(data),
            },
        )


class AppCommandTool:
    """Virtual loader: expands the Command Registry into flat brain tools.

    Registered under the ``app-command`` entry point (gated by ROUTER_TOOLS);
    the factory calls :meth:`expand` and registers the returned per-command
    tools — the loader itself never appears in the LLM tool set.
    """

    name: str = "app-command"
    risk_tier: str = "monitor"
    is_virtual_loader: bool = True

    def __init__(
        self,
        app_resolver: Any | None = None,
        control_key_resolver: Any | None = None,
        transport: Any | None = None,
        config_resolver: Any | None = None,
    ) -> None:
        self._runtime = _Runtime(
            app_resolver, control_key_resolver, transport, config_resolver
        )

    def expand(self) -> list[RegistryCommandTool]:
        """One tool per registry command."""
        from dodaios.commands.registry import get_registry

        return [RegistryCommandTool(cmd, self._runtime) for cmd in get_registry()]
