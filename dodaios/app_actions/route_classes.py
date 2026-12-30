"""What each changing route of the app is to its callers: the one table.

A change asks first unless ``RUNS_FREELY`` names it, so a new route nobody has looked
at asks. ``test_every_changing_route_has_a_class`` fails until it has a class:

* it sends, publishes, deletes, signs out or decides what may start by itself
  (``docs/risky-actions.md``): ``ASKS``, or ``x-jarvis-dangerous`` on the route, which
  also makes the person's own CLI want ``--yes``. Every ``DELETE`` and every route that
  takes a permission field asks without an entry;
* only the person may do it: ``catalog._EXCLUDED`` or ``_EXCLUDED_OPERATIONS``, and
  ``AT_THE_WINDOW`` or ``LIFTS_A_STOP`` where the app refuses everybody else as well;
* anything else: ``RUNS_FREELY``, with ``ASKS_FOR_VALUE`` or ``PERSONS_FIELDS`` where one
  field of the body decides, ``WRITES_FILES`` where a file it names does, and
  ``RUNS_CODE`` where the code it brings does.

A WebSocket is in ``PERSONS_SOCKETS`` or in ``OPEN_SOCKETS``
(``test_every_socket_has_a_class``); without a class the assistant's programs are refused.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable


def route_patterns(entries: Iterable[str]) -> list[re.Pattern[str]]:
    """The entries as patterns of ``<method> <path>``.

    ``*`` is any method (``WS`` for a WebSocket), ``CHANGE`` any but a read, ``**`` everything
    below a path, ``{me}`` a group of that name.
    """
    found = []
    for entry in entries:
        method, _, path = entry.partition(" ")
        method = {"*": "[A-Z]+", "CHANGE": "(?:POST|PUT|PATCH|DELETE)"}.get(method, method)
        path = re.sub(r"\{(\w+)\}", lambda m: "(?P<me>[^/]+)" if m[1] == "me" else "[^/]+", path)
        path = path.removesuffix("**") + "(?:/.*)?" if path.endswith("**") else path
        found.append(re.compile(f"{method} {path}", re.S))
    return found


#: Only the person, at the app's window: what copies, stores or deletes a login or key of
#: theirs. Neither the control key nor a tool of the app gets an answer
#: (``ui/web/society_caller.py``), and none of it is an app action (``catalog.is_excluded``).
AT_THE_WINDOW: Final[tuple[str, ...]] = (
    "POST /api/agentic-ide/browser/profiles/import",
    "POST /api/computers/{computer_id}/claude-token",
    "POST /api/computers/{computer_id}/copy-login",
    "POST /api/computers/{computer_id}/github",
    "DELETE /api/settings/unreadable-credentials",
    "POST /api/society/agents/{agent_id}/browser/import-logins",
    "DELETE /api/society/agents/{agent_id}/credentials/{env}",
    "DELETE /api/society/agents/{agent_id}/logins/{key}",
    "CHANGE /api/trust/credentials**",
    "CHANGE /api/trust/vault**",
)

#: The person as well, also in their own terminal, but no tool of the assistant
#: (``safety/stop_hold.py``).
LIFTS_A_STOP: Final[tuple[str, ...]] = (
    "POST /api/trust/resume-everything",
    "DELETE /api/trust/stop-holds",
)

#: The WebSockets no program of the assistant opens. What is sent there is typed, spoken,
#: clicked or answered as the person, or opening one starts something (a browser, a call, what
#: waits in a chat). The window, the person's own programs and the phone line are let in.
PERSONS_SOCKETS: Final[tuple[str, ...]] = (
    "WS /api/agent-chat/sessions/{session_id}/ws",
    "WS /api/agentic-ide/pty/{name}",
    "WS /api/society/agents/{agent_id}/browser/live",
    "WS /api/society/browser/panel/live",
    "WS /api/telephony/media",
    "WS /api/workspace/pty/{key}",
    "WS /ws",
    "WS /ws/audio",
    "WS /ws/realtime-transport",
)

#: The others only show something and are judged like the read that shows the same. That of the
#: Chrome extension has none: it wants the token of the person's pairing, and only takes orders.
OPEN_SOCKETS: Final[dict[str, str]] = {
    "/api/agent-chat/factory/stream": "/api/agent-chat/factory/orders",
    "/api/society/browser/chrome/connect": "",
}


def _table(text: str) -> frozenset[str]:
    return frozenset(line.strip() for line in text.strip().splitlines())


#: Leaves the computer: published, sent to someone, or a login handed on.
_SENDS: Final = _table("""
    POST /api/agentic-ide/git/branch/pull-request
    POST /api/agentic-ide/git/branch/push
    POST /api/agentic-ide/git/pull-request
    POST /api/agentic-ide/git/push
    POST /api/agentic-ide/git/scm/push
    POST /api/agentic-ide/git/scm/push-tags
    POST /api/agentic-ide/git/scm/sync
    POST /api/feedback
    POST /api/friends/{friend_id}/messages
""")

#: Gone afterwards, or only for a short time to be had back.
_DELETES: Final = _table("""
    POST /api/agentic-ide/git/scm/discard
    POST /api/agentic-ide/git/scm/discard-all
    POST /api/agentic-ide/git/scm/stash/drop
    POST /api/folio/runs/{run_id}/reject
    POST /api/memory/vault/forget
""")

#: Removes a saved login; only the person can sign in again.
_SIGNS_OUT: Final = _table("""
    POST /api/antigravity/logout
    POST /api/channels/slack/disconnect
    POST /api/claude/logout
    POST /api/clis/{name}/disconnect
    POST /api/codex/logout
    POST /api/devin/logout
    POST /api/grok-build/logout
""")

#: The provider the person's next chat runs on (``core/self_mod/provider_lock.py`` has
#: the same intent), and one more coding agent, which can do more unasked than the mode
#: they picked. A chat that goes on in the vendor's own app leaves the limits it has here.
#: What the lead may start by itself is marked on its routes. Whether a memory
#: is private is the person's word: it outranks what the learning review says later.
#: And whose subscription found on the computer work may run on.
_DECIDES_FOR_THE_PERSON: Final = _table("""
    POST /api/agent-accounts/found
    POST /api/agent-chat/lead/first-seat
    POST /api/agent-chat/sessions/{session_id}/open-in-app
    POST /api/agent-chat/sessions/{session_id}/siblings
    PUT /api/agent-chat/selection
    PUT /api/memory/vault/items/{memory_id}/sensitive
""")

#: A message starts a turn in that chat, with the rights the chat has. Rewording one that
#: waits there is the person's alone (``catalog._EXCLUDED_OPERATIONS``).
_SPEAKS_IN_A_CHAT: Final = _table("""
    POST /api/agent-chat/sessions/{session_id}/messages
    POST /api/agent-chat/sessions/{session_id}/queue/resume
""")

ASKS: Final[frozenset[str]] = (
    _SENDS | _DELETES | _SIGNS_OUT | _DECIDES_FOR_THE_PERSON | _SPEAKS_IN_A_CHAT
)

#: Of what asks: gone for good afterwards, so an "Always allow" on its card answers that one
#: time (``approvals._never_remembered``).
GONE_FOR_GOOD: Final[frozenset[str]] = _table("""
    DELETE /api/agent-chat/sessions/{session_id}
    DELETE /api/appshot/library
    DELETE /api/appshot/library/{shot_id}
    DELETE /api/chat-library/projects/{project_id}
    DELETE /api/chats/text/{cid}
    DELETE /api/contacts/{slug}
    DELETE /api/dictation/history
    DELETE /api/dictation/history/{entry_id}
    DELETE /api/memory/facts
    DELETE /api/memory/vault/items/{memory_id}
    DELETE /api/nodes/{node_id}
    DELETE /api/outputs/{slug}
    DELETE /api/outputs/{slug}/files/{path}
    DELETE /api/skills/{name}
    DELETE /api/team-threads/{team_id}
    DELETE /api/workflows/{workflow_id}
    POST /api/memory/vault/forget
    POST /api/skills/bulk-delete
""")

#: A free route that asks for one value of one field. Aborting a merge throws away the
#: conflicts solved so far, as a discard does; continuing loses nothing. A reset of the
#: playground deletes what was made in it; opening it does not. ``None``: every value but
#: nothing. A number of appshots to keep deletes the older ones.
ASKS_FOR_VALUE: Final[dict[str, tuple[str, str | bool | None]]] = {
    "POST /api/agentic-ide/git/playground": ("reset", True),
    "POST /api/agentic-ide/git/scm/operation": ("action", "abort"),
    "PUT /api/appshot/settings": ("keep_newest", None),
}

#: The fields only the person sets, on a route that is offered otherwise
#: (``core/self_mod/forbidden.py``): which server the window opens, what starts at login,
#: whether the screen may be looked at at all, and at which number a card is read out, or an
#: agent could have its own answered by whoever picks up there.
PERSONS_FIELDS: Final[dict[str, frozenset[str]]] = {
    "PUT /api/appshot/settings": frozenset({"enabled"}),
    "PUT /api/notify/settings": frozenset({"urgent_call"}),
    "PUT /api/settings/background": frozenset(
        {"background_only_at_login", "persistent_server", "server_url"}
    ),
}

#: The fields of a free route that name the files it changes in the folder of its workspace.
#: It asks for the app's own safety records and the settings of a coding agent
#: (``safety.command_limits.changes_a_record``), as the file tools of a chat do.
WRITES_FILES: Final[dict[str, tuple[str, ...]]] = {
    "PUT /api/agentic-ide/workspaces/{workspace_id}/text-file": ("path",),
    "POST /api/agentic-ide/workspaces/{workspace_id}/entries": ("path",),
    "POST /api/agentic-ide/workspaces/{workspace_id}/entries/copy": ("destination",),
    "POST /api/agentic-ide/workspaces/{workspace_id}/entries/move": ("source", "destination"),
    "POST /api/agentic-ide/workspaces/{workspace_id}/search/replace": ("paths",),
}

#: The free routes that run code a request brings, in the program under the debugger. It is
#: judged as the shell line that does the same (``debugging.manager.shell_line``).
RUNS_CODE: Final[frozenset[str]] = _table("""
    POST /api/agentic-ide/debug/sessions
    PUT /api/agentic-ide/debug/sessions/{session_id}/breakpoints
    POST /api/agentic-ide/debug/sessions/{session_id}/context
    POST /api/agentic-ide/debug/sessions/{session_id}/evaluate
""")

RUNS_FREELY: Final[frozenset[str]] = _table("""
    POST /api/agent-accounts
    PUT /api/agent-accounts/active
    PATCH /api/agent-accounts/{account_id}
    POST /api/agent-chat/attention/focus
    PUT /api/agent-chat/lead/brief
    POST /api/agent-chat/lead/fresh-start
    POST /api/agent-chat/lead/insights/categories/{category}/unmute
    POST /api/agent-chat/lead/insights/{insight_id}/feedback
    POST /api/agent-chat/lead/insights/{insight_id}/undo
    PUT /api/agent-chat/lead/life-admin
    POST /api/agent-chat/lead/life-admin/items/{item_id}/dismiss
    POST /api/agent-chat/lead/life-admin/items/{item_id}/done
    POST /api/agent-chat/lead/life-admin/items/{item_id}/prepare
    POST /api/agent-chat/lead/prepared/{item_id}/{outcome}
    PUT /api/agent-chat/lead/proactive
    POST /api/agent-chat/lead/proactive/checkin
    POST /api/agent-chat/lead/proactive/scan
    POST /api/agent-chat/lead/rituals/{ritual_id}/prepare
    POST /api/agent-chat/pick-folder
    POST /api/agent-chat/preload
    POST /api/agent-chat/sessions/from-terminal
    POST /api/agent-chat/sessions/{session_id}/checkpoints/{turn_id}/changes/preview
    POST /api/agent-chat/sessions/{session_id}/cloud/apply
    POST /api/agent-chat/sessions/{session_id}/cloud/sync
    POST /api/agent-chat/sessions/{session_id}/fork
    POST /api/agent-chat/sessions/{session_id}/handover
    PATCH /api/agent-chat/sessions/{session_id}/marks
    POST /api/agent-chat/sessions/{session_id}/side-threads/{side_id}/stop
    POST /api/agent-chat/sessions/{session_id}/side-threads/{side_id}/to-main
    POST /api/agent-chat/sessions/{session_id}/switch-runner
    POST /api/agent-chat/sessions/{session_id}/warm
    POST /api/agent-chat/thread-groups
    PUT /api/agent-chat/thread-groups/order
    PATCH /api/agent-chat/thread-groups/{group_id}
    POST /api/agent-chat/thread-groups/{group_id}/chats
    PUT /api/agent-chat/thread-order
    PUT /api/agent-chat/voice-chat
    PUT /api/agentic-ide/accounts/active
    PUT /api/agentic-ide/accounts/auto-switch
    PUT /api/agentic-ide/accounts/limit-resume
    PUT /api/agentic-ide/accounts/model-fallback
    PUT /api/agentic-ide/accounts/provider-failover
    POST /api/agentic-ide/accounts/switch
    POST /api/agentic-ide/control-plane/verify-visual
    POST /api/agentic-ide/debug/sessions
    PUT /api/agentic-ide/debug/sessions/{session_id}/breakpoints
    POST /api/agentic-ide/debug/sessions/{session_id}/context
    POST /api/agentic-ide/debug/sessions/{session_id}/evaluate
    POST /api/agentic-ide/debug/sessions/{session_id}/expand
    POST /api/agentic-ide/debug/sessions/{session_id}/resume
    POST /api/agentic-ide/debug/sessions/{session_id}/stop
    POST /api/agentic-ide/folders/create
    POST /api/agentic-ide/folders/native
    POST /api/agentic-ide/folders/resolve
    POST /api/agentic-ide/git/branch/open
    POST /api/agentic-ide/git/branch/update
    POST /api/agentic-ide/git/commit
    POST /api/agentic-ide/git/fetch
    PUT /api/agentic-ide/git/github/binding
    POST /api/agentic-ide/git/github/clone
    POST /api/agentic-ide/git/github/review/states
    POST /api/agentic-ide/git/merge
    POST /api/agentic-ide/git/playground
    POST /api/agentic-ide/git/prepare
    POST /api/agentic-ide/git/projects
    POST /api/agentic-ide/git/pull
    POST /api/agentic-ide/git/pull-request/generate
    POST /api/agentic-ide/git/scm/branch/create
    POST /api/agentic-ide/git/scm/branch/rename
    POST /api/agentic-ide/git/scm/checkout
    POST /api/agentic-ide/git/scm/cherry-pick
    POST /api/agentic-ide/git/scm/commit
    POST /api/agentic-ide/git/scm/fetch
    POST /api/agentic-ide/git/scm/follow-main/clear-lock
    POST /api/agentic-ide/git/scm/generate-commit-message
    POST /api/agentic-ide/git/scm/ignore
    POST /api/agentic-ide/git/scm/merge
    POST /api/agentic-ide/git/scm/operation
    POST /api/agentic-ide/git/scm/pull
    POST /api/agentic-ide/git/scm/rebase
    POST /api/agentic-ide/git/scm/remote/add
    POST /api/agentic-ide/git/scm/revert
    POST /api/agentic-ide/git/scm/stage
    POST /api/agentic-ide/git/scm/stage-all
    POST /api/agentic-ide/git/scm/stash
    POST /api/agentic-ide/git/scm/stash/apply
    POST /api/agentic-ide/git/scm/tag/create
    POST /api/agentic-ide/git/scm/undo-commit
    POST /api/agentic-ide/git/scm/unstage
    POST /api/agentic-ide/git/scm/unstage-all
    POST /api/agentic-ide/git/switch
    POST /api/agentic-ide/git/thread-status/batch
    POST /api/agentic-ide/git/worktrees/prune
    PUT /api/agentic-ide/launch-presets
    POST /api/agentic-ide/layout/weights
    PUT /api/agentic-ide/mode
    POST /api/agentic-ide/notifications/read
    PUT /api/agentic-ide/offload-on-quit
    PUT /api/agentic-ide/prompt-writer
    POST /api/agentic-ide/remote-copy
    POST /api/agentic-ide/resources/end
    POST /api/agentic-ide/resume
    POST /api/agentic-ide/runtime/stop
    POST /api/agentic-ide/skills
    POST /api/agentic-ide/skills/derive
    PUT /api/agentic-ide/skills/order
    PATCH /api/agentic-ide/skills/{skill_id}
    POST /api/agentic-ide/skills/{skill_id}/used
    PUT /api/agentic-ide/surface-context
    POST /api/agentic-ide/terminal-target/open
    POST /api/agentic-ide/terminal-target/reveal
    POST /api/agentic-ide/terminals/refold
    POST /api/agentic-ide/terminals/{name}/archive
    POST /api/agentic-ide/terminals/{name}/fork
    POST /api/agentic-ide/terminals/{name}/move
    POST /api/agentic-ide/terminals/{name}/place
    PUT /api/agentic-ide/terminals/{name}/recap
    POST /api/agentic-ide/terminals/{name}/recap/refresh
    POST /api/agentic-ide/terminals/{name}/start
    POST /api/agentic-ide/terminals/{name}/transfer
    PATCH /api/agentic-ide/terminals/{terminal}
    PUT /api/agentic-ide/ui-preferences
    PUT /api/agentic-ide/workspaces/active
    PUT /api/agentic-ide/workspaces/order
    PATCH /api/agentic-ide/workspaces/{workspace_id}
    PUT /api/agentic-ide/workspaces/{workspace_id}/editor-state/backup
    PUT /api/agentic-ide/workspaces/{workspace_id}/editor-state/tabs
    POST /api/agentic-ide/workspaces/{workspace_id}/entries
    POST /api/agentic-ide/workspaces/{workspace_id}/entries/copy
    POST /api/agentic-ide/workspaces/{workspace_id}/entries/move
    POST /api/agentic-ide/workspaces/{workspace_id}/entries/restore
    POST /api/agentic-ide/workspaces/{workspace_id}/place
    POST /api/agentic-ide/workspaces/{workspace_id}/python/{action}
    POST /api/agentic-ide/workspaces/{workspace_id}/restore
    POST /api/agentic-ide/workspaces/{workspace_id}/search/replace
    PUT /api/agentic-ide/workspaces/{workspace_id}/terminal-order
    PUT /api/agentic-ide/workspaces/{workspace_id}/text-file
    POST /api/antigravity/test
    POST /api/appshot/drag-file
    POST /api/appshot/latest/card
    PUT /api/appshot/latest/image
    POST /api/appshot/library/{shot_id}/open
    POST /api/appshot/open-editor
    POST /api/appshot/pending/claim
    POST /api/appshot/recording/start
    POST /api/appshot/recording/stop
    POST /api/appshot/recording/{recording_id}/export
    POST /api/appshot/recording/{recording_id}/open-editor
    POST /api/appshot/recording/{recording_id}/save
    PUT /api/appshot/settings
    POST /api/appshot/take
    POST /api/board/bio/feedback
    POST /api/board/bio/regenerate
    POST /api/board/personal/refresh
    PUT /api/chat-library/projects/order
    POST /api/chat-library/projects/scratch
    PATCH /api/chat-library/projects/{project_id}
    POST /api/chat-library/projects/{project_id}/open-in
    POST /api/chat-library/projects/{project_id}/reveal
    POST /api/chats
    POST /api/chats/voice/new
    POST /api/chats/{kind}/{cid}/resume
    POST /api/chats/{kind}/{cid}/speak
    POST /api/claude/test
    POST /api/clis/test-run
    POST /api/clis/{name}/check
    POST /api/clis/{name}/install
    POST /api/clis/{name}/spawn-external
    POST /api/codex/test
    POST /api/computer-use/switch
    POST /api/computers/check-all
    POST /api/computers/local
    PUT /api/computers/placement
    POST /api/computers/placement/pick
    PATCH /api/computers/{computer_id}
    POST /api/computers/{computer_id}/check
    POST /api/computers/{computer_id}/routes
    PUT /api/computers/{computer_id}/routes/order
    POST /api/contacts
    POST /api/contacts/import
    PATCH /api/contacts/{slug}
    POST /api/custom-apis/{api_id}/actions/{action_id}/run
    POST /api/debug/emit-test-event
    POST /api/designs
    PUT /api/designs/active
    POST /api/designs/reset
    POST /api/devin/test
    POST /api/dictation/history/{entry_id}/discard
    POST /api/dictation/history/{entry_id}/restore
    POST /api/dictation/paste-last
    POST /api/dictation/polish/test
    PUT /api/dictation/settings
    POST /api/dictation/start
    POST /api/dictation/stop
    POST /api/dictionary
    PATCH /api/dictionary/{entry_id}
    POST /api/docs/reload
    POST /api/docs/{slug}/open
    POST /api/downloads/canopy
    POST /api/downloads/canopy/start
    POST /api/downloads/canopy/update
    POST /api/downloads/open
    POST /api/downloads/reveal
    POST /api/downloads/save
    POST /api/environments/{env_id}/probe
    POST /api/environments/{env_id}/threads
    POST /api/folio/bets/{bet_id}/uses
    POST /api/folio/bets/{bet_id}/{step}
    PUT /api/folio/bets/{bet_id}
    POST /api/folio/confirm
    POST /api/folio/pause
    PUT /api/folio/projects/{key}
    POST /api/folio/projects/{key}/bets
    PUT /api/folio/projects/{key}/charter
    POST /api/folio/projects/{key}/charter/confirm
    POST /api/folio/projects/{key}/charter/discard
    POST /api/folio/projects/{key}/charter/draft
    PUT /api/folio/projects/{key}/shares
    POST /api/folio/proposals
    POST /api/folio/proposals/{proposal_id}/discard
    POST /api/folio/proposals/{proposal_id}/seal
    POST /api/folio/runs/{run_id}/approve
    POST /api/folio/runs/{run_id}/changes
    POST /api/folio/runs/{run_id}/stop
    POST /api/folio/scout
    POST /api/folio/worth
    POST /api/friends
    PATCH /api/friends/{friend_id}
    POST /api/friends/{friend_id}/channels
    POST /api/frontier/ack
    POST /api/grok-build/test
    POST /api/jarvis-agent/model
    POST /api/jarvis-agent/switch
    POST /api/live/composer
    POST /api/living-pages/{page_id}/resume
    POST /api/living-pages/{page_id}/stop
    POST /api/local-gpu/libraries
    PUT /api/looks/active
    POST /api/marketplace/community/refresh
    POST /api/marketplace/plugins/{plugin_id}/connect/prepare
    POST /api/marketplace/plugins/{plugin_id}/connect/start
    POST /api/marketplace/publish/validate
    POST /api/mcps/{name}/disable
    POST /api/mcps/{name}/stop
    POST /api/memory/facts
    POST /api/memory/vault/import
    POST /api/memory/vault/import/read
    POST /api/memory/vault/import/save
    POST /api/memory/vault/items
    PUT /api/memory/vault/items/{memory_id}
    POST /api/memory/vault/items/{memory_id}/end
    POST /api/memory/vault/items/{memory_id}/pin
    PUT /api/memory/vault/items/{memory_id}/scope
    PUT /api/memory/vault/pause
    POST /api/memory/vault/undo/{undo_id}
    POST /api/missions/{mission_id}/amend
    PATCH /api/mobile/devices/{device_id}
    POST /api/nodes
    PATCH /api/nodes/{node_id}
    POST /api/nodes/{node_id}/clip/captions
    POST /api/nodes/{node_id}/clip/export
    POST /api/nodes/{node_id}/clip/media
    POST /api/nodes/{node_id}/clip/silences
    POST /api/nodes/{node_id}/clip/transcribe
    POST /api/nodes/{node_id}/comments
    POST /api/nodes/{node_id}/duplicate
    POST /api/nodes/{node_id}/edit
    POST /api/nodes/{node_id}/files
    POST /api/nodes/{node_id}/preview
    POST /api/nodes/{node_id}/revert
    PUT /api/nodes/{node_id}/scene
    PUT /api/nodes/{node_id}/spec
    POST /api/nodes/{node_id}/upkeep/resume
    POST /api/nodes/{node_id}/upkeep/stop
    POST /api/nodes/{node_id}/whiteboard
    POST /api/notify/reminders
    POST /api/notify/reminders/capture
    POST /api/notify/reminders/{memory_id}/done
    POST /api/notify/reminders/{memory_id}/snooze
    POST /api/notify/test
    POST /api/onboarding/complete
    POST /api/onboarding/decline-terms
    POST /api/onboarding/first-conversation
    POST /api/onboarding/step
    POST /api/onboarding/tour-complete
    PUT /api/outputs/preferred-opener
    POST /api/outputs/{slug}/files/{path}/open-native
    POST /api/outputs/{slug}/files/{path}/open-with
    POST /api/outputs/{slug}/files/{path}/reveal
    POST /api/outputs/{slug}/files/{path}/share
    POST /api/outputs/{slug}/open
    POST /api/pets
    POST /api/pets/active
    PUT /api/pets/active
    PATCH /api/profile/field
    PUT /api/profile/raw
    POST /api/profile/reviews/{idx}/accept
    POST /api/profile/reviews/{idx}/reject
    POST /api/providers/local-realtime/managed-server/brain
    POST /api/providers/local-realtime/managed-server/install
    POST /api/providers/local-realtime/managed-server/start
    POST /api/providers/local-realtime/managed-server/stop
    POST /api/providers/local-voice/selftest
    PUT /api/providers/local-voice/settings
    POST /api/providers/local-voice/setup
    PUT /api/providers/{provider_id}/cu-model
    POST /api/providers/{provider_id}/local-install
    POST /api/providers/{provider_id}/local-models/assistant/run
    POST /api/providers/{provider_id}/local-models/assistant/test
    PUT /api/providers/{provider_id}/local-models/hf/enabled
    POST /api/providers/{provider_id}/local-models/hf/pull
    PUT /api/providers/{provider_id}/local-models/models/{name}/options
    PUT /api/providers/{provider_id}/local-models/roles/{role}
    PUT /api/providers/{provider_id}/local-models/runtime/autostart
    PUT /api/providers/{provider_id}/local-models/runtime/idle-release
    POST /api/providers/{provider_id}/local-models/server/test
    POST /api/providers/{provider_id}/local-models/verify
    PUT /api/providers/{provider_id}/model
    POST /api/providers/{provider_id}/ollama-runtime/start
    POST /api/providers/{provider_id}/pull
    PUT /api/providers/{provider_id}/realtime-options
    POST /api/providers/{provider_id}/realtime-voice-preview
    POST /api/providers/{provider_id}/test
    POST /api/realtime/switch
    POST /api/remote-tunnel/stop
    POST /api/screen-context/capture
    POST /api/screen-context/classify
    POST /api/screen-context/{capture_id}/consume
    POST /api/self-build/{build_id}/undo
    POST /api/self-change/rollback-since
    POST /api/self-change/{change_id}/keep
    POST /api/self-change/{change_id}/rollback
    POST /api/self-improvement/pause
    POST /api/sessions/{session_id}/open-with
    POST /api/sessions/{session_id}/save
    PUT /api/settings/appearance
    PUT /api/settings/audio-devices
    PUT /api/settings/background
    PUT /api/settings/bar-follow-cursor
    PUT /api/settings/bar-persistent
    PUT /api/settings/bar-size
    PUT /api/settings/keep-awake
    PUT /api/settings/keybindings
    PUT /api/settings/keybinds
    PUT /api/settings/music
    PUT /api/settings/mute-music
    POST /api/settings/open-external
    POST /api/settings/open-path
    PUT /api/settings/overlay-style
    PUT /api/settings/reply-language
    POST /api/settings/resolve-path
    PUT /api/settings/silence-window
    PUT /api/settings/sound-effects
    POST /api/settings/speaker-mute
    PUT /api/settings/stt-language
    PUT /api/settings/tts-volume
    PUT /api/settings/ui-language
    POST /api/settings/wake-word/activation
    POST /api/settings/wake-word/self-test
    POST /api/setup/readiness/celebrated
    POST /api/setup/starter-plans/{plan_id}
    POST /api/skills
    POST /api/skills/catalog/search
    POST /api/skills/creator/author
    POST /api/skills/creator/commit
    POST /api/skills/creator/draft
    POST /api/skills/creator/refine
    POST /api/skills/creator/validate
    POST /api/skills/import
    POST /api/skills/import-local
    POST /api/skills/match-test
    PUT /api/skills/order
    POST /api/skills/query
    POST /api/skills/reload
    POST /api/skills/{name}/disable
    POST /api/socials
    PATCH /api/socials/{entry_id}
    POST /api/society/agents/{agent_id}/chat
    POST /api/society/agents/{agent_id}/model
    POST /api/society/agents/{agent_id}/readiness
    POST /api/society/agents/{agent_id}/routines-seen
    PATCH /api/society/agents/{agent_id}/routines/{task_id}
    POST /api/society/agents/{agent_id}/skills/{slug}/promote
    PUT /api/society/agents/{agent_id}/template
    POST /api/society/approvals
    POST /api/society/browser/install
    POST /api/society/browser/profiles
    POST /api/society/memory/recall
    POST /api/society/memory/{knowledge_id}/dismiss
    POST /api/society/onboarding/start
    PUT /api/society/provider-prefs
    POST /api/society/rooms
    PUT /api/society/routine-parking
    POST /api/society/starters/preview
    POST /api/stt/switch
    POST /api/tasks/client-timezone
    PATCH /api/tasks/{task_id}
    POST /api/telephony/selftest
    POST /api/telephony/test
    POST /api/trust/stop-everything
    POST /api/trust/undo/{undo_id}
    POST /api/tts/preview
    POST /api/tts/read-aloud
    POST /api/tts/switch
    POST /api/tts/voice
    POST /api/ui/layout
    POST /api/ui/open
    POST /api/ui/shell-painted
    POST /api/voice/call
    PUT /api/voice/gemini/options
    POST /api/voice/hangup
    POST /api/voice/mic-mute
    POST /api/voice/startup-failed
    PUT /api/voice/voices
    POST /api/voice/warm
    POST /api/window/background
    POST /api/window/command
    POST /api/window/detach
    POST /api/window/focus
    POST /api/window/fullscreen
    POST /api/window/reattach
    POST /api/window/zoom
    PATCH /api/workflows/{workflow_id}
    POST /api/workflows/{workflow_id}/run
    POST /api/workspace/agents/{name}/recheck
    POST /api/workspace/launch
""")
