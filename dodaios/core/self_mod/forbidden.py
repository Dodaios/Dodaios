"""Hard-refuse path patterns — the defense-in-depth deny layer.

Extracted from ``registry.py`` so both the registry AND the schema introspector
can consult it without an import cycle (the introspector must skip these paths
while walking; the registry delegates ``is_forbidden`` here).

Forbidden paths today are the **secrets / privileged sections** — never readable
or writable via self-mod or the Control API (the original Plan-§AP-9 set).

**Self-lockout (Wave 1.2):** the goal was to additionally refuse settings that
would disable the very channel needed to reverse them by voice. The honest
finding during implementation: the schema exposes almost no such switch, and the
architecture already closes the real vectors —

* STT/TTS have no enable flags (you cannot turn them off via config at all);
* ``brain.providers.enabled`` is a ``list`` → the schema walker skips it, so the
  provider list can never be emptied by voice (the "kill the active brain"
  vector); guarded by ``test_self_lockout_provider_list_not_mutable``;
* a config that breaks the boot is caught by the writer's reload-test + auto
  rollback, and a chat/Settings fallback channel always remains.

So no broad self-lockout wildcards are added here — they would only block
legitimate commands ("turn the wake word off") that are reversible via chat.
If a genuine self-lockout scalar appears in the schema later, add its exact
path (not a wildcard) to ``FORBIDDEN_PATTERNS``.
"""
from __future__ import annotations

import re
from fnmatch import fnmatchcase

FORBIDDEN_PATTERNS: tuple[str, ...] = (
    # --- Secrets / privileged sections (Plan-§AP-9) ---
    "security.*",
    "safety.*",  # risk-tier whitelist/blacklist — never via self-mod or Control API
    "mcp_server.*",
    "harness.*",
    # Paid API fallback for missions — spends the user's money. Only the
    # Settings route (x-jarvis-dangerous) or an explicit CLI call may flip it,
    # never voice, chat, self-mod or an agent (dodaios/missions/capacity.py).
    "missions.paid_api_fallback",
    # The self-building loop's limits and its kill switch: the person sets
    # them, never the loop or an agent (docs/self-build.md).
    "self_build.*",
    # Whether delegated coding runs are recorded, and later how their output is
    # checked: a check the checked side could switch off is no check. The person
    # sets it in the config file, never voice, chat, self-mod or an agent
    # (dodaios/orchestrator/verification).
    "rsi.*",
    # Profile selection (YAML overlay loader), phase6 safety flags, runtime/CLI
    # binary paths, proxy/integration/marketplace/live/memory/UI security config.
    "profile.name",
    "phase6.*",
    "codex.*",
    "team_proxy.*",
    "integrations.*",
    "marketplace.*",
    "google.*",
    "live.*",
    "memory.*",
    "jarvis_agents.*",
    "sub_agents.*",  # its earlier name, which an old jarvis.toml still loads
    "board.*",
    "background.*",
    "autostart.*",
    "telemetry.*",
    "computer_use.enabled",
    "computer_use.strict_verify",
    "computer_use.verify_after_each_step",
    "agentic_ide.follow_main",
    "agentic_ide.glm.*",
    "ui.dev_mode",
    "ui.vite_dev_url",
    "ui.auth_token_env",
    "ui.require_browser_login",
    "ui.admin_api_port",
    "ui.preferred_opener",
    "screen_context.*",  # whether the screen may be looked at, and what is masked in it
    "tts.service_account_path",
    "brain.frontier_auto_apply",
    "brain.voice_confirm",
    "brain.local_fallback",
    "skills.auto_fire_min_band",
    "ack_brain.*",
    "jarvisx.save_dir",
    "latency.log_path",
    # Whatever ends in one of these, however the words are joined (``_plain``)
    "*_api_key",
    "*_token",
    "*_secret",
    "*_password",
    "*_password_hash",
    "*_credential",
    "*_credentials",
    "*_authorization",
)


def _plain(name: str) -> str:
    """One spelling for ``apiKey``, ``API-Key`` and ``api_key``."""
    return re.sub(r"[^\w.*]|_", "", name).lower()


_PLAIN_PATTERNS = tuple(_plain(pattern) for pattern in FORBIDDEN_PATTERNS)


def is_forbidden(path: str) -> bool:
    """True if ``path`` belongs to a protected / self-lockout section.

    In every spelling of its names, and with everything below a protected one.
    """
    parts = _plain(path).strip(".").split(".")
    if parts == [""]:
        return True
    for depth in range(1, len(parts) + 1):
        name = ".".join(parts[:depth])
        for pattern in _PLAIN_PATTERNS:
            if fnmatchcase(name, pattern) or name == pattern.removesuffix(".*"):
                return True
    return False


__all__ = ["FORBIDDEN_PATTERNS", "is_forbidden"]
