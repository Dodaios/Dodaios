"""One pane of a grid workspace, as the registry holds it.

:class:`Terminal` is the pane's whole state: its call-sign, its coding CLI and
account, its live PTY and screen, and what it was last told. It lives apart
from :mod:`.session`, which holds the registry that opens, attaches and closes
panes, because that module had grown past what one file should hold. Every
name here is imported back into :mod:`.session`, so ``session.Terminal`` and
the other existing import paths keep working.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any
from uuid import uuid4

from dodaios.workspace import cli_voice

from . import prompt_history, recap_engine, resume_store
from .activity import NO_READING, Reading, has_work_behind_it, observed
from .agent_sessions import ResumeHandle, can_fork
from .terminal_input import TerminalQueryResponder, TerminalQueryWatch
from .transcript import ReplayBuffer, Transcript

Status = str  # "pending" | "live" | "exited" | "error"


def _session() -> ModuleType:
    """The registry's module, looked up when a pane needs one of its rules.

    Not imported at the top: it imports this module. Reading the rule through
    it at call time also keeps it the one place that rule is defined.
    """
    from . import session

    return session


def account_label(account_id: str | None) -> str | None:
    """The display name of a pane's account, or ``None`` when it has none."""
    if not account_id:
        return None
    from dodaios import agent_accounts

    account = agent_accounts.resolve(account_id)
    return account.label if account is not None else None


def account_labels(account_ids: Iterable[str | None]) -> dict[str, str | None]:
    """:func:`account_label` for many panes from ONE listing of the account store.

    Per pane, every state read re-read the store once per platform, on the event
    loop. Searched in ``agent_accounts.resolve``'s order: built-in logins first.
    """
    wanted = {account_id for account_id in account_ids if account_id}
    if not wanted:
        return {}
    from dodaios import agent_accounts

    known: dict[str, str] = {}
    for account in sorted(agent_accounts.all_accounts(), key=lambda a: not a.builtin):
        known.setdefault(account.id, account.label)
    return {account_id: known.get(account_id) for account_id in wanted}


@dataclass(slots=True)
class PaneViewer:
    """One attached screen and the geometry it most recently reported."""

    output: Any
    exit: Any
    cols: int
    rows: int
    #: Called — synchronously, ``(cols, rows)`` — whenever the shared PTY takes
    #: a size this viewer did not ask for, so a screen that no longer holds the
    #: pane can follow the one that does (see ``Registry._announce_geometry``).
    #: ``None`` for a viewer that only consumes bytes.
    geometry: Any = None


@dataclass(frozen=True, slots=True)
class PendingPromptAttachmentBatch:
    """One explicitly targeted drop waiting for a spoken pane prompt."""

    batch_id: str
    attachments: tuple[Any, ...]
    files: tuple[str, ...]


@dataclass(slots=True)
class Terminal:
    """One named pane: a call-sign, an agent, and its live PTY (if attached)."""

    # The url-safe key ("t1"), and the call-sign as it is written and spoken
    # ("T1"). The name is the pane's IDENTITY, not a live read of where it
    # sits: it is handed out from the grid position the pane is opened at and
    # then stays put, so an instruction cannot land in a different agent
    # because a neighbouring pane closed between hearing it and sending it.
    key: str
    name: str
    agent: str  # "claude" | "codex"
    display_name: str  # "Claude Code"
    index: int
    # Stable for THIS pane's lifetime and deliberately unrelated to its visible
    # call-sign. A closed T1 and a new T1 are different panes; a renamed T1 is
    # still the same pane. Prompt-history files use this id to preserve exactly
    # that boundary across app restarts.
    history_id: str = field(default_factory=lambda: uuid4().hex)
    prompt_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    # Hidden from the chat-mode session list. The pane itself keeps running —
    # archive is a list filter, not a close. Survives a restart because the
    # resume snapshot carries it, so a cleaned-up sidebar stays cleaned up.
    archived: bool = False
    # Coarse "where does this pane roughly sit" HINTS, derived from the
    # workspace's layout tree by `_renumber` after every structural change —
    # never authoritative. The tree (``Session.layout``) is the geometry now:
    # the flat two-axis grid these fields came from could not say "beside the
    # top pane only" ("split right" was a full-height column by construction,
    # so splitting the top pane of a stack restructured the whole workspace —
    # reported with a drawing on 2026-08-12, fixed by the tree). The two
    # integers survive because consumers that only SPEAK about the grid
    # ("the top-left terminal", the resume offer's dots) still think in
    # columns, and because older builds reading a new resume snapshot can
    # still place every pane somewhere sensible.
    column: int = 0
    slot: int = 0
    # Which subscription of `agent` this pane runs on (see dodaios.agent_accounts).
    # Resolved to a concrete id when the pane is CREATED, never read live at
    # spawn time: flipping the global default must not silently re-point a pane
    # that is already on screen — least of all one mid-conversation, which would
    # hand a resumed transcript to an account that has never seen it.
    account: str | None = None
    # True only when `account` was DELIBERATELY chosen — named in the wizard's
    # per-pane picker, passed explicitly to the API, or carried over by
    # splitting such a pane. False for a pane that simply followed the
    # workspace's active account at creation. Splits consult this: only a
    # deliberate seat is worth propagating. Without the distinction every pane
    # inherited its anchor's account, so in a workspace whose panes all shared
    # one seat the subscription switcher could never reach a single new pane —
    # the 2026-08-12 report: "I changed my subscriptions twice and it doesn't
    # change", with every split resurrecting the seat the user had just left.
    account_pinned: bool = False
    # A seat switch that waits for this pane's turn to end (see
    # `seat_switch`): moving a working agent would cut its step off, so the
    # move is recorded here and carried out the moment the pane is idle.
    pending_account: str | None = None
    # Set by a seat move: the next start must look for the NEWEST copy of the
    # conversation across every seat of this CLI (`seat_handoff`), because
    # the seat it now runs on may hold none, or an older one from before an
    # earlier switch.
    seat_carry: bool = False
    # The usage-limit stop (epoch seconds) a seat switch already answered. The
    # carried transcript still ends in that stop; without this the new seat
    # would read it as its own limit and switch again.
    limit_handled_at: float = 0.0
    # What this pane was OPENED on: the model, the effort level and the
    # permission stance picked for it before it started
    # (:mod:`dodaios.workspace.launch_picks`). Empty means "whatever the CLI
    # itself defaults to", which is what every pane opened before these
    # existed still gets.
    #
    # Held for the pane's whole life rather than spent at spawn, because a
    # resume rebuilds the launch argv from scratch: without them a pane that
    # came back from a restart would quietly drop to the CLI's defaults while
    # its header still claimed the picks it was opened on. A running CLI owns
    # these three from the moment it starts — changing one here would be a
    # label the process never sees, so nothing writes them after the spawn
    # EXCEPT `Registry.apply_picks`, which writes one only after the CLI's own
    # command for it was typed into the pane and left the input line: then the
    # process has seen it, and the field says what the pane runs on now.
    model: str = ""
    effort: str = ""
    permission_mode: str = ""
    #: What its programs tell the app about who they work for, when an agent opened the pane
    #: (``pane_launch.opened_for``). Empty for the person's own.
    told: dict[str, str] = field(default_factory=dict)
    #: When `apply_picks` last changed each of the three (epoch seconds), so
    #: the timeline can tell a pick the chat just typed in from the older
    #: value the CLI's record still carries until its next reply.
    picked_at: dict[str, float] = field(default_factory=dict)
    # Where this pane's agent runs, when that is NOT the workspace folder: the
    # git worktree a fork was opened in (see `Registry.fork_terminal`). Empty
    # means the workspace folder, which is every pane that is not such a fork.
    # `branch` is that worktree's branch, shown in the pane header.
    folder: str = ""
    branch: str = ""
    # The conversation this pane is a COPY of, until its first process has
    # copied it. Spent by `attach` on the first spawn (the copy then has its
    # own handle in `resume`), so a restart afterwards resumes the copy rather
    # than forking the original a second time.
    fork_from: ResumeHandle | None = None
    # Set on a pane opened for a chat thread's own conversation (the CLI's
    # built-in voice mode, :mod:`.thread_voice`): that thread's session id, and
    # when the pane took the conversation over (ms).
    thread_id: str = ""
    thread_since_ms: int = 0
    # Where this pane's agent RUNS when that is a connected computer rather
    # than this machine (``dodaios.computers``): the computer's id, the folder
    # there, and the snapshot commit the code left here as. The agent then
    # lives in a tmux session on that computer and keeps working while this
    # app is closed; this pane is only its viewer. Empty = this machine.
    computer_id: str = ""
    remote_folder: str = ""
    offload_snapshot: str = ""
    # Set while the pane's folder is on its way to (or back from) its
    # computer: a viewer attaching then is told "not yet" instead of starting
    # the agent in the wrong place. Never persisted.
    placing: str = ""
    # The last placement's one-line report for the UI ("Not copied: .env").
    notice: str = ""
    status: Status = "pending"
    pty_id: str | None = None
    # The geometry the PTY ACTUALLY holds, as last handed to `setwinsize`.
    #
    # Not derivable from anything else that was already here, which is why it
    # exists. `transcript.cols` looks like the same number and is not: it is the
    # DISPLAY mirror, and it drifts from the PTY in both directions. `resize`
    # floors a request before recording it there, so the transcript can hold a
    # size the child was never given; and `Transcript.resize` stores whatever it
    # is handed while its own `ScreenBuffer` clamps to `screen.MIN_COLS` (20), so
    # `transcript.cols` can equally hold a size the replayed grid is not in.
    # Two things were reading it as the real geometry — the reattach fallback and
    # the below-the-floor rescue — and only the PTY's own numbers can answer the
    # question both are really asking: what size is the AGENT drawing in?
    #
    # Zero until the first spawn, meaning "no process has been sized yet".
    pty_cols: int = 0
    pty_rows: int = 0
    # Set just before this pane's agent is killed on purpose (viewer gone, pane
    # closed, workspace closed). A killed process reports a failure exit exactly
    # like a crashed one, so without this the resume self-healing in `attach`
    # would helpfully restart an agent somebody had just stopped — and it would
    # then run on unwatched, which is the whole thing the kill prevents.
    stopping: bool = False
    exit_code: int | None = None
    # Restored from the snapshot: was this pane's agent running when the app
    # last saved? Read once, by ``_resume_after_reboot``.
    was_running: bool = False
    # Re-joined after an app restart while its last checkpoint saw it working:
    # whatever it finished in the meantime nobody was watching. The pane
    # watcher reads this once, on first sight, to report that finish instead
    # of treating it as history (``notifications.ActivityWatcher._step``).
    worked_while_detached: bool = False
    error: str = ""
    started_at: float | None = None
    last_output_at: float | None = None
    # When anything was last typed INTO this pane — every keystroke, not only a
    # submitted line. It exists to keep the activity detector honest: a terminal
    # echoes what a person types, so "this pane is producing output" means the
    # agent is working only when nobody is at the keyboard. Without it, pausing
    # mid-sentence in a pane reads as an agent that just finished.
    last_input_at: float | None = None
    # When this pane's PTY was last RESIZED — a re-join with a new geometry, a
    # grid re-layout, the repaint nudge. A full-screen TUI answers a size change
    # by redrawing its whole frame, and that redraw is output plus a changed
    # screen: exactly the two signals the activity detector reads as "working".
    # Movement in the shadow of this stamp is the pane being redrawn, not the
    # agent working — see `activity._resize_shadowed`.
    last_resize_at: float | None = None
    # Resized while its agent was still loading, before it had taken the whole
    # screen — so no repaint check could run for that size, and a CLI that was
    # not listening yet may still be drawing for the size it was born with.
    # Settled once the input line appears (see `_prompt_ready_then_settle`).
    resized_while_booting: bool = False
    prompts_sent: int = 0
    last_prompt: str = ""
    # Runtime-only ownership of a result requested through Jarvis, never a UI field.
    delegation_result: Any = None
    delegation_probe_at: float = 0.0
    # The current process's records are kept as a fallback if the local history
    # file cannot be written. The full durable history is loaded only when its
    # UI is opened, never in the workspace-state hot path.
    prompt_records: list[prompt_history.PromptHistoryEntry] = field(
        default_factory=list, repr=False, compare=False
    )
    # Explicitly targeted drops waiting for this pane's next spoken prompt.
    # A batch is reserved by identity before composition and removed only after
    # a successful PTY write. The lock protects short state transitions; model
    # and PTY awaits never run while it is held. Ephemeral by design: this is a
    # pending gesture, not workspace history worth restoring after a restart.
    pending_prompt_attachment_batches: list[PendingPromptAttachmentBatch] = field(
        default_factory=list, repr=False, compare=False
    )
    pending_prompt_attachment_reservations: set[str] = field(
        default_factory=set, repr=False, compare=False
    )
    pending_prompt_attachment_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock, repr=False, compare=False
    )
    # When the last prompt was handed to this pane, as a wall-clock timestamp.
    #
    # The receipt the user is shown is built from THIS rather than from the
    # terminal stream, and that is the whole point. A pane proves a prompt
    # arrived by echoing it, which requires a chain of things to have gone
    # right at one particular moment: the pane on screen, its output un-parked,
    # its socket up, the emulator painted. Every link in that chain has failed
    # in production at least once, and each failure looks identical from the
    # user's chair — Jarvis says it sent the brief and the pane shows nothing,
    # so the honest conclusion is that Jarvis lied. A timestamp in the state
    # cannot be missed: it is read at mount, at every reconnect and at every
    # poll, so the receipt is still there when somebody looks ten minutes later.
    last_prompt_at: float | None = None
    # When this pane was last GIVEN something to do — by Jarvis or by a person
    # pressing Enter in it. Distinct from `last_prompt_at`, which only knows
    # about the injection path, and from `last_input_at`, which counts every
    # arrow key.
    #
    # It exists because the activity detector reads MOVEMENT, and a coding CLI
    # moves plenty on its own: starting up, it paints a banner, a model line and
    # whatever warnings it has, then stands still. That is indistinguishable
    # from an agent finishing a job, so a freshly opened workspace rang its bell
    # once per pane — sometimes twice, when the startup drawing came in two
    # bursts — for work nobody had asked for. A pane nobody has given an
    # instruction cannot have finished one, and this is how that is known.
    last_submit_at: float | None = None
    # Did the last prompt actually leave the input line? None = none sent yet.
    submitted: bool | None = None
    # Was the last prompt Jarvis sent typed into a RUNNING turn (native
    # steering) rather than at an idle prompt? Read by the delivery receipt.
    last_send_mid_turn: bool = False
    # The jobs-ledger id of the newest tracked submission (dodaios.orchestrator.jobs).
    last_job_id: str = ""
    # A hand-pressed Enter on an injected prompt is being checked against the
    # screen. Kept explicit so another Enter stays on the verified path rather
    # than being mistaken for a brand-new manual instruction.
    manual_submit_pending: bool = False
    manual_submit_token: int = 0
    bracketed_paste_active: bool = False
    # Did it arrive with its line structure intact? False means the pane
    # rejected the pasted block and the single-line fallback carried it — worth
    # seeing in the log, because it silently costs prompt readability.
    sent_multiline: bool = False
    # Where this pane's conversation lives inside the coding CLI's own history.
    # The pane is the window; this is what the window looks at, and it is the
    # only reason a closed browser is survivable (see .agent_sessions).
    resume: ResumeHandle | None = None
    # Is a conversation-id lookup in flight for this pane, and when did the last
    # ROUND begin (monotonic — a wall clock can jump)? Both exist because the
    # lookup now has more than one trigger: the pane starting, and the pane's
    # conversation actually beginning. Without them a busy pane would stack a
    # round on top of every keystroke that submits, and two rounds racing each
    # other could hand one conversation to two panes. Never persisted: they
    # describe a running pane, not the workspace on disk.
    lookup_running: bool = False
    lookup_at: float = 0.0
    # Did the CURRENT agent process continue that conversation, or start empty?
    # Reported honestly rather than assumed: a resume can fail, and a user who
    # is told "resumed" and gets an amnesiac agent has been lied to.
    resumed: bool = False
    # Did the last viewer re-join an agent that never stopped (rather than
    # starting one)? A different claim from `resumed`, and both are worth
    # telling apart on screen: "continued its conversation" means a NEW process
    # picked up an old transcript, "still running" means the same process has
    # been working the whole time you were looking somewhere else.
    reattached: bool = False
    # Was this pane last observed actively working? Checkpointed into the
    # resume snapshot by the pane watcher. Evidence only — nothing is ever
    # typed on its strength: a re-joined agent that was working and has since
    # stopped is reported by the bell (``worked_while_detached``), and a
    # resumed Claude pane finishes an interrupted turn by itself
    # (``agent_sessions.resume_env``).
    resume_continuation_needed: bool = False
    # This pane's agent died because the PTY host went away under a running
    # app (not because it exited): it is resumed once a host is back.
    lost_with_host: bool = False
    # Has this pane's screen been observed STANDING STILL since its current
    # process started?
    #
    # This says only that restore/startup repainting has settled. It never proves
    # work: that requires a submission stamped with this process generation.
    # Keeping the claims separate prevents both startup replay and later MCP or
    # status redraws from retracting a valid Continue offer. Raised by the
    # notification sweep on an observed still screen (two looks, never one),
    # cleared on every spawn, and never persisted.
    idle_seen: bool = False
    # What this pane is DOING, as the activity sweep last observed it: working,
    # waiting, asking, starting, exited, failed (see `.activity`). Empty until
    # the first sweep has looked at this pane, and for a plain terminal, which
    # runs no agent and therefore has no job to be in the middle of.
    #
    # Stamped here rather than kept inside the sweep because whether a screen is
    # MOVING can only be seen across two looks, and everything else that wants
    # the answer — the workspace state, the pane list's poll — is a request
    # handler with exactly one look. `activity_at` is when the observation was
    # taken (so a reader can tell a live reading from one left behind by a sweep
    # that has since died), `activity_since` when the pane entered this state
    # (so "waiting" can be shown with how long it has been waiting).
    activity: str = ""
    activity_at: float = 0.0
    activity_since: float = 0.0
    # The task's start, independent of activity detection and app uptime.
    work_started_at: float = 0.0
    work_pty_id: str = ""
    # Monotonic identity for the process currently occupying this pane. The
    # notification watcher outlives PTYs, so it uses this to discard the old
    # process's screen fingerprint before interpreting a replacement process.
    process_generation: int = 0
    # The process generation that most recently received a real instruction.
    # A startup repaint has no such stamp, even if the pane resumes an old
    # conversation whose historical prompt count is non-zero.
    submit_generation: int = -1
    # The process generation re-joined after an app restart while its agent
    # already had a job — a conversation on disk, prompts sent, or work seen at
    # the last checkpoint. The instruction behind that job was submitted in the
    # previous app's lifetime, so ``submit_generation`` cannot prove it; this
    # does, for exactly this process (a respawn moves the generation on).
    # Without it every re-joined agent read "done" while still working. The
    # same proof is stamped on a process RESUMED to finish a turn that was cut
    # off mid-work (``agent_sessions.resume_env``): it carries on by itself, so
    # no submit in this lifetime exists either.
    adopted_generation: int = -1
    transcript: Transcript = field(default_factory=Transcript)
    # The RAW output stream, kept so the next viewer can be handed the screen
    # this pane is actually showing. Cleared on a fresh spawn, so what a viewer
    # replays always belongs to the process it is now watching.
    replay: ReplayBuffer = field(default_factory=ReplayBuffer)
    # Answers the emulator queries the agent's CLI asks on startup. It lives on
    # the TERMINAL rather than on the viewer's socket for two reasons: the PTY
    # outlives its viewers, and the replay handed to a re-joining viewer carries
    # the original queries — answering those a second time would write the reply
    # into a prompt the agent has long since opened, which is the corruption
    # this exists to prevent. Only live output reaches it.
    queries: TerminalQueryResponder = field(default_factory=TerminalQueryResponder)
    # When this process's CLI asked its terminal questions (colours, version,
    # keyboard protocol…) — seen in the output the app receives, so on every
    # backend including the PTY host. A prompt is not typed into a CLI that is
    # still asking (``fleet_actions.terminal_questions_settled``).
    terminal_queries: TerminalQueryWatch = field(default_factory=TerminalQueryWatch)
    # Where this pane's output currently goes, or None while nobody is looking.
    #
    # A mutable slot rather than a closure captured at spawn time, and that is
    # what makes switching workspaces survivable: the agent keeps running with
    # no viewer, and a new viewer takes the slot without the PTY ever noticing.
    # Bound at spawn, cleared on detach, replaced on re-attach.
    viewer_output: Any = None
    viewer_exit: Any = None
    # EVERY viewer currently attached to this pane, newest last. Each entry
    # keeps its callbacks plus its most recently reported geometry, so promoting
    # an older viewer restores the one shared PTY to the screen now watching it.
    # ``viewer_output`` above is the newest entry — the OWNER — which is a
    # different question from who gets to see the screen.
    #
    # One slot was enough only while a pane could be open in one place. It can
    # be open in several: the desktop app and a browser tab, two windows, a
    # contributor's dev server beside the app. Every one of them attaches to the
    # same pane, and with a single slot the last to connect took the output and
    # every other viewer went silent for good — an agent typing away behind a
    # screen that never moved again, indistinguishable from a dead terminal, and
    # only a reload brought it back (reported 2026-07-28, where a leftover tab
    # from an earlier session quietly held the output of the panes the user was
    # watching).
    #
    # Output is therefore fanned out to all of them, while the OWNER keeps the
    # decisions that must have exactly one answer: the pseudo-terminal's size,
    # and who is allowed to hand the slot back (see ``resize`` and ``detach``).
    watchers: list[PaneViewer] = field(default_factory=list, repr=False, compare=False)
    # Viewers that want to be TOLD when this pane is handed a prompt, rather
    # than having to notice it in the output stream.
    #
    # Separate from ``watchers`` because it answers a different question. That
    # list carries the agent's screen, and a screen is exactly what fails to
    # prove a delivery: the pane may be parked, its emulator unpainted, its
    # socket reconnecting, or the CLI may simply redraw its input box without
    # the text ever scrolling into view. Every one of those has happened, and
    # each time the user was told the brief was sent and saw nothing.
    #
    # So delivery is announced on its own channel, and the state carries it too
    # (``last_prompt_at``) for the viewer that was not connected at that
    # instant. Neither is a substitute for the other: this one is immediate and
    # lossy, the state is durable and up to one poll late.
    prompt_viewers: list[Any] = field(default_factory=list, repr=False, compare=False)
    # Serializes THIS pane's attach path — see `SessionRegistry.attach`.
    #
    # A pane is routinely connected to more than once in the same instant: the
    # panes of a restored workspace reconnect in a burst while the workspace is
    # still opening, are answered "not yet", and retry — and a retry that
    # overlaps the attempt it replaces is two sockets asking for one pane. The
    # spawn path awaits three times between asking "is a process already
    # running?" and recording the one it starts — a cold-start slot, the
    # account's filesystem work, the spawn itself — so a second attempt walked
    # straight through that gap and started a SECOND agent for one call-sign.
    #
    # Measured 2026-07-28: two `claude --resume <the same id>` processes for one
    # pane, a grid of black panes whose transcripts were filling normally, and
    # orphaned CLIs burning a subscription with nothing left holding their ids.
    # The newer spawn takes the viewer slot and clears the replay buffer, which
    # is exactly what leaves the viewer that IS on screen attached to nothing —
    # and an agent's TUI paints itself once, so nothing arrives to correct it.
    #
    # Per pane rather than one registry-wide lock: attaches to DIFFERENT panes
    # must stay concurrent, or opening a workspace of a dozen agents would queue
    # every cold start behind the slowest one.
    attach_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)
    # Set by every chunk the pane's process prints (`Registry._input_line_shown`).
    output_seen: asyncio.Event = field(default_factory=asyncio.Event, repr=False, compare=False)
    # Is a background replay of this pane's queued output already scheduled?
    # (`screen_settle.settle_soon`.)
    settle_scheduled: bool = field(default=False, repr=False, compare=False)

    def to_dict(self, *, account_labels: Mapping[str, str | None] | None = None) -> dict[str, Any]:
        # ``account_labels``: resolved for several panes at once by the caller
        # (see :func:`account_labels`); a pane missing from it resolves its own.
        # Read the replayed screen ONCE. `lines()` walks the whole scrollback,
        # and both the line count below and the recap want it — asking twice per
        # pane per poll is a cost with nothing to show for it.
        lines = self.transcript.lines()
        # The model-written recap when one has been produced for this pane, the
        # deterministic one until then. Reading only — the refresh is scheduled
        # by the /recaps poll, which is the caller that knows a human is
        # actually looking at this workspace. Only the headline and detail go
        # out from here, so the recap is not asked to explain itself.
        summary = recap_engine.recap_for(self, lines=lines, explain=False)
        reading = self.reading()
        return {
            "key": self.key,
            # The call-sign key is reusable after a pane closes. The chat rail
            # needs the pane lifetime to keep arrival order honest across a
            # workspace remount and to put a replacement T1 at the bottom.
            "history_id": self.history_id,
            "name": self.name,
            "agent": self.agent,
            "display_name": self.display_name,
            # Can Jarvis type into this pane at all? False for a plain terminal,
            # which is a shell prompt rather than an agent — the prompt bar and
            # the voice path both have to know, or they would offer a target
            # that refuses every instruction sent to it.
            "accepts_prompts": _session().accepts_prompts(self.agent),
            # What this pane was OPENED on. Empty means "the CLI's own
            # default", which is every pane opened before these existed. Read
            # by the surfaces that SAY what a session runs on — otherwise the
            # picks would be visible only on the command line, and a list of
            # panes could not tell an Opus session from a Sonnet one.
            "model": self.model,
            "effort": self.effort,
            "permission_mode": self.permission_mode,
            "index": self.index,
            "column": self.column,
            "slot": self.slot,
            "status": self.status,
            "exit_code": self.exit_code,
            "error": self.error,
            "started_at": self.started_at,
            "last_output_at": self.last_output_at,
            "idle_seconds": (
                None if self.last_output_at is None else round(time.time() - self.last_output_at, 1)
            ),
            "prompts_sent": self.prompts_sent,
            # A composed brief runs to MAX_PROMPT_CHARS (6 000); nothing reads
            # more than the opening line back (the UI never renders the field
            # at all), while the full text used to ride along in every /state
            # poll AND every model-facing status payload — per pane. 200 chars
            # matches the focus block's per-pane budget.
            "last_prompt": self.last_prompt[:200],
            # How long the delivered text really is, so a client can say "1 of
            # 2 400 characters" instead of presenting the 200-char excerpt as
            # if it were everything that was sent.
            "last_prompt_chars": len(self.last_prompt),
            # WHEN it was handed over. Cheap enough for every poll (one float),
            # and it is what turns "this pane has a last prompt" into "this pane
            # was given a prompt at 15:42:07" — a claim the user can check
            # against what they just heard Jarvis say. See the field's own
            # comment for why the receipt may not be built from the terminal
            # stream instead.
            "last_prompt_at": self.last_prompt_at,
            "submitted": self.submitted,
            "lines_captured": len(lines),
            # What this pane is doing, in the two lengths the header needs: one
            # clause for the label (which the pane's width will clip) and one or
            # two sentences for the tooltip behind it. Derived, never stored —
            # see .recap for why it is computed on read.
            "recap": summary.headline,
            "recap_detail": summary.detail,
            # Is this pane's agent still on the job, or has it stopped? See
            # `.reading` — the one question the pane list could not answer, and
            # the reason it used to say "live" at a terminal that had been
            # finished for twenty minutes. Empty for a plain shell.
            "activity": reading.activity,
            "activity_since": reading.since,
            # Whether a still screen means "finished" or "never asked for
            # anything" — the same picture, and not the same news.
            "worked": has_work_behind_it(self),
            "resumed": self.resumed,
            # Whether a handle EXISTS, never the handle itself: it is an
            # internal pointer into the CLI's history and no client needs it.
            "has_resume": self.resume is not None,
            # Chat-mode session list only. The grid still draws every pane.
            "archived": self.archived,
            "account": self.account,
            "account_label": (
                account_labels[account]
                if (account := self.account) and account_labels and account in account_labels
                else account_label(self.account)
            ),
            # Set only for a pane running in a git worktree of its own.
            "folder": self.folder,
            "branch": self.branch,
            # Set only for a pane running on a connected computer.
            "computer_id": self.computer_id,
            "remote_folder": self.remote_folder,
            # Can this pane be forked with its conversation? False for a CLI
            # without a fork of its own — the fork then starts a fresh chat.
            "can_fork": can_fork(self.agent),
            # The CLI's own voice mode (None = it has none). A pane on another
            # computer would open that computer's microphone.
            "cli_voice": None if self.computer_id else cli_voice.describe(self.agent),
        }

    def to_row(self) -> dict[str, Any]:
        """This pane as ONE LINE in a list of conversations.

        Deliberately not ``to_dict``: that payload walks the pane's whole
        scrollback twice (the line count and the recap) and carries the layout
        and prompt statistics with it. A session list polls every open
        workspace's panes on a clock, so a dozen scrollback walks per poll is
        the difference between a list and a stutter — and none of what it pays
        for is a line in that list.

        What survives is what the line actually shows: who this pane is, what
        it was last asked to do, and whether it is still doing it. The activity
        reading is the same one the grid's badge uses (:mod:`.activity`), so a
        pane cannot say "working" in one place and "done" in the other.
        """
        from .task_state import row_activity

        return {
            "key": self.key,
            # The pane's LIFETIME id, not its call-sign: T1 is handed on to a
            # replacement pane, and a list that keys on the call-sign would
            # quietly show the newcomer's row as the dead one's.
            "history_id": self.history_id,
            "name": self.name,
            "agent": self.agent,
            "display_name": self.display_name,
            "accepts_prompts": _session().accepts_prompts(self.agent),
            "status": self.status,
            "exit_code": self.exit_code,
            **row_activity(self),
            "started_at": self.started_at,
            "last_output_at": self.last_output_at,
            # The opening of what was last asked of it — the closest thing a
            # terminal has to a chat's title. Capped like the full state's copy.
            "last_prompt": self.last_prompt[:200],
            "last_prompt_at": self.last_prompt_at,
            # The pane's title as its header last showed it — pinned, written by
            # the model, or the work-naming floor read off the screen on the
            # last header poll — else the last prompt sent, else the message
            # that opened the CLI's own conversation. From memory alone, never
            # computed here: this list must not walk a scrollback (see above).
            # Empty only for a pane that has been asked nothing anywhere; the
            # list then names the CLI.
            "recap": recap_engine.known_headline(self),
            # Whether a readable conversation could exist for this pane at all.
            # Whether one is actually on disk is the transcript endpoint's
            # answer; this only says the pane holds a handle to look up.
            "has_resume": self.resume is not None,
            "archived": self.archived,
            "account": self.account,
            "account_label": account_label(self.account),
            "cli_voice": None if self.computer_id else cli_voice.describe(self.agent),
            "thread_id": self.thread_id,
            "voice_call": _session().thread_voice.call_of(self),
        }

    def reading(self) -> Reading:
        """Is this pane's agent working, or has it stopped — and since when?

        One place, because two clients ask: the workspace state (what a pane
        opens with) and the pane-list poll (what it says from then on), and a
        pane described as working by one and finished by the other is worse than
        either answer alone.

        A plain terminal reads as nothing at all. It is a shell prompt, not an
        agent: it stands still for its whole life, so every word this vocabulary
        has would be a claim about a job it was never given.
        """
        if not _session().accepts_prompts(self.agent):
            return NO_READING
        return observed(self)

    def to_snapshot(self) -> resume_store.SnapshotTerminal:
        """This pane as the resume store remembers it."""
        return resume_store.SnapshotTerminal(
            key=self.key,
            name=self.name,
            agent=self.agent,
            history_id=self.history_id,
            archived=self.archived,
            column=self.column,
            slot=self.slot,
            resume=self.resume,
            prompts_sent=self.prompts_sent,
            account=self.account,
            account_pinned=self.account_pinned,
            continuation_needed=self.resume_continuation_needed,
            work_started_at=self.work_started_at,
            work_pty_id=self.work_pty_id,
            model=self.model,
            effort=self.effort,
            permission_mode=self.permission_mode,
            told=self.told,
            folder=self.folder,
            branch=self.branch,
            fork_from=self.fork_from,
            thread_id=self.thread_id,
            thread_since_ms=self.thread_since_ms,
            computer_id=self.computer_id,
            remote_folder=self.remote_folder,
            offload_snapshot=self.offload_snapshot,
            running=self._counts_as_running(),
        )

    def _counts_as_running(self) -> bool:
        """Should a reboot bring this pane's agent back?

        A live agent, obviously. So is one that died with anything but a clean
        exit: a host that went away with the machine reports an unknown code,
        and a crash is exactly what recovery is for. An agent that exited 0
        ended by itself (``/exit``, a finished task) and stays ended, and a
        pane that never started keeps what the last snapshot said about it.
        """
        if self.status == "live":
            return True
        if self.status == "exited":
            return self.exit_code != 0
        if self.status == "pending":
            return self.was_running
        return False

    def cwd(self, workspace_folder: str) -> str:
        """The folder this pane's agent runs in: its own worktree, else the workspace's."""
        return self.folder or workspace_folder


def output_viewers(term: Terminal) -> list[Any]:
    """Every output callback this pane should write to, newest last.

    Falls back to the owner slot alone when nothing registered — a test (or any
    caller) that sets ``viewer_output`` by hand still gets its output.
    """
    if term.watchers:
        return [viewer.output for viewer in term.watchers]
    return [term.viewer_output] if term.viewer_output is not None else []


def exit_viewers(term: Terminal) -> list[Any]:
    """The same, for the one-shot "the agent stopped" callback."""
    if term.watchers:
        return [viewer.exit for viewer in term.watchers if viewer.exit is not None]
    return [term.viewer_exit] if term.viewer_exit is not None else []
