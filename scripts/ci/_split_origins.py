"""Which file a split-out file was taken from, for the lane classifier and the test selector.

When code moves out of ``a.py`` into ``a_parts/x.py`` (or any new module), the lanes and the
tests that watched ``a.py`` must watch ``x.py`` too. Some moves show in the name (``x.py`` ->
``x/``, ``x_parts/``, ``<area>_routes/``); the rest are listed here, once, and read by
``classify_changes``, ``agent_runtime_suite.touches`` and ``select_tests``.

A split-out file gets at least every lane and every test of its origin. Add a split here in
the commit that makes it; ``tests/unit/ci/test_split_origins.py`` fails when a path listed
here, or its origin, no longer exists.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: split-out file, or folder (ending in ``/``), -> the file or package facade it came from.
ORIGINS: dict[str, str] = {
    "dodaios/ui/desktop_boot.py": "dodaios/ui/desktop_app.py",
    "dodaios/speech/realtime_session_runner.py": "dodaios/speech/pipeline.py",
    "dodaios/speech/pipeline_parts/": "dodaios/speech/pipeline.py",
    "dodaios/realtime/session_parts/": "dodaios/realtime/session.py",
    "dodaios/brain/manager_parts/": "dodaios/brain/manager.py",
    "dodaios/brain/tool_use_loop_guards.py": "dodaios/brain/tool_use_loop.py",
    "dodaios/agentic_ide/intent_parts/": "dodaios/agentic_ide/intent.py",
    "dodaios/agent_chat/service_parts/": "dodaios/agent_chat/service.py",
    "dodaios/agent_chat/runner_cli/": "dodaios/agent_chat/runner_cli/__init__.py",
    "dodaios/ui/web/server_parts/": "dodaios/ui/web/server.py",
    "dodaios/commands/defs/": "dodaios/commands/registry.py",
    "dodaios/cu/loop_steps.py": "dodaios/cu/engine.py",
    "dodaios/missions/controller/orchestrator_parts/": (
        "dodaios/missions/controller/orchestrator.py"
    ),
    # Code that left dodaios/core so that core imports no higher package.
    "dodaios/brain/task_seats.py": "dodaios/core/task_agent.py",
    "dodaios/setup/secret_slot_sources.py": "dodaios/core/secret_slots.py",
    # The fixed names stay in core but their listing is read through the setup module:
    # a change to either half is judged as both.
    "dodaios/core/secret_slots.py": "dodaios/setup/secret_slot_sources.py",
    "dodaios/ui/background_launch.py": "dodaios/core/background_service.py",
    "dodaios/live/config.py": "dodaios/core/live_config.py",
    # Code that moved down into core from a higher module.
    "dodaios/core/worker_provider_slugs.py": "dodaios/missions/worker_runtime/provider_map.py",
    "dodaios/core/overlay_style_aliases.py": "dodaios/ui/overlay_styles.py",
    "dodaios/core/paste_chords.py": "dodaios/dictation/insert.py",
    "dodaios/core/ollama_endpoint.py": "dodaios/brain/ollama_pull.py",
    "dodaios/core/instance.py": "dodaios/desktop_shell/desktop_log.py",
    # The app-icon, MSIX and foreground helpers moved out of ui; the old modules re-export
    # them. A change to either half can break the callers of the other, so each is judged
    # as both.
    "dodaios/desktop_shell/icon_utils.py": "dodaios/ui/icon_utils.py",
    "dodaios/ui/icon_utils.py": "dodaios/desktop_shell/icon_utils.py",
    "dodaios/desktop_shell/msix_redirection.py": "dodaios/ui/msix_redirection.py",
    "dodaios/ui/msix_redirection.py": "dodaios/desktop_shell/msix_redirection.py",
    "dodaios/platform/foreground_grant.py": "dodaios/ui/foreground_grant.py",
    "dodaios/ui/foreground_grant.py": "dodaios/platform/foreground_grant.py",
    # The restart helper, the desktop file log and the native dialogs moved out of ui;
    # the old modules re-export them (the relauncher stays runnable with ``-m``). A
    # change to either half can break the callers of the other, so each is judged as both.
    "dodaios/desktop_shell/relauncher.py": "dodaios/ui/relauncher.py",
    "dodaios/ui/relauncher.py": "dodaios/desktop_shell/relauncher.py",
    "dodaios/desktop_shell/desktop_log.py": "dodaios/ui/desktop_log.py",
    "dodaios/ui/desktop_log.py": "dodaios/desktop_shell/desktop_log.py",
    "dodaios/desktop_shell/native_dialog.py": "dodaios/ui/native_dialog.py",
    "dodaios/ui/native_dialog.py": "dodaios/desktop_shell/native_dialog.py",
    # The look manifest, loader and installer moved out of ui; the old modules re-export
    # them. A change to either half can break the callers of the other, so each is judged
    # as both.
    "dodaios/looks/manifest.py": "dodaios/ui/looks/manifest.py",
    "dodaios/ui/looks/manifest.py": "dodaios/looks/manifest.py",
    "dodaios/looks/loader.py": "dodaios/ui/looks/loader.py",
    "dodaios/ui/looks/loader.py": "dodaios/looks/loader.py",
    "dodaios/looks/install.py": "dodaios/ui/looks/install.py",
    "dodaios/ui/looks/install.py": "dodaios/looks/install.py",
    # The bar's placement and saved position were split out of the bar's interaction module
    # into desktop_shell; the old module keeps the click resolver and re-exports the rest. A
    # change to either half can break the callers of the other, so each is judged as both.
    "dodaios/desktop_shell/bar_placement.py": "dodaios/ui/dodaiosbar/interaction.py",
    "dodaios/ui/dodaiosbar/interaction.py": "dodaios/desktop_shell/bar_placement.py",
    # The WebSocket wire models moved next to the web channel; the old module re-exports
    # them. A change to either half can break the callers of the other, so each is judged
    # as both.
    "dodaios/channels/ws_schema.py": "dodaios/ui/web/schema.py",
    "dodaios/ui/web/schema.py": "dodaios/channels/ws_schema.py",
    # A plugin's stored auth state moved out of the marketplace routes into the
    # marketplace package; the routes import it from there. A change to either half can
    # break the callers of the other, so each is judged as both.
    "dodaios/marketplace/plugin_status.py": "dodaios/ui/web/marketplace_routes.py",
    "dodaios/ui/web/marketplace_routes.py": "dodaios/marketplace/plugin_status.py",
    # The plugin token store and its locks moved into core; the old modules re-export
    # them. A change to either half can break the callers of the other, so each is
    # judged as both.
    "dodaios/core/plugin_token_store.py": "dodaios/marketplace/token_store.py",
    "dodaios/marketplace/token_store.py": "dodaios/core/plugin_token_store.py",
    "dodaios/core/credential_lock.py": "dodaios/marketplace/credential_lock.py",
    "dodaios/marketplace/credential_lock.py": "dodaios/core/credential_lock.py",
    # The provider catalogue and the dictation families moved into dodaios.providers; the
    # old modules re-export or import them. A change to either half can break the callers
    # of the other, so each is judged as both.
    "dodaios/providers/catalog.py": "dodaios/ui/web/provider_spec.py",
    "dodaios/ui/web/provider_spec.py": "dodaios/providers/catalog.py",
    "dodaios/providers/polish_families.py": "dodaios/dictation/polish_client.py",
    "dodaios/dictation/polish_client.py": "dodaios/providers/polish_families.py",
    "dodaios/providers/families.py": "dodaios/ui/web/provider_families.py",
    "dodaios/ui/web/provider_families.py": "dodaios/providers/families.py",
}


def _norm(path: str) -> str:
    return path.strip().replace("\\", "/")


def origins_of(path: str, repo: Path = REPO) -> list[str]:
    """Every file ``path`` was split out of (empty for a file that is its own origin)."""
    path = _norm(path)
    found: list[str] = []
    for key, origin in ORIGINS.items():
        if (path == key or (key.endswith("/") and path.startswith(key))) and origin != path:
            found.append(origin)
    parts = path.split("/")
    if parts[:3] == ["dodaios", "ui", "web"] and len(parts) > 4 and parts[3].endswith("_routes"):
        area = "/".join(parts[:4])
        module = area + ".py"
        origin = module if (repo / module).is_file() else area + "/__init__.py"
        if origin != path:
            found.append(origin)
    return list(dict.fromkeys(found))


def with_origins(paths: Iterable[str], repo: Path = REPO) -> list[str]:
    """``paths`` plus the origin of each, so a caller judges a split-out file as its origin."""
    out: list[str] = []
    for raw in paths:
        out.append(raw)
        out += origins_of(raw, repo)
    return list(dict.fromkeys(out))


def missing_entries(repo: Path = REPO) -> list[str]:
    """Mapped paths or origins that do not exist."""
    gone: list[str] = []
    for key, origin in ORIGINS.items():
        target = repo / key
        exists = target.is_dir() if key.endswith("/") else target.is_file()
        if not exists:
            gone.append(key)
        if not (repo / origin).is_file():
            gone.append(origin)
    return gone
