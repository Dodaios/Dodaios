"""The tables of the chat store (``store.AgentChatStore``)."""

from __future__ import annotations

from typing import Final

SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS agent_chat_sessions (
    session_id       TEXT PRIMARY KEY,
    title            TEXT NOT NULL DEFAULT '',
    provider         TEXT NOT NULL DEFAULT '',
    model            TEXT NOT NULL DEFAULT '',
    effort           TEXT NOT NULL DEFAULT '',
    cwd              TEXT NOT NULL DEFAULT '',
    permission_mode  TEXT NOT NULL DEFAULT 'bypass',
    vendor_session   TEXT,
    created_ms       INTEGER NOT NULL,
    updated_ms       INTEGER NOT NULL,
    message_count    INTEGER NOT NULL DEFAULT 0,
    preview          TEXT NOT NULL DEFAULT '',
    surface          TEXT NOT NULL DEFAULT 'agent',
    account_id       TEXT NOT NULL DEFAULT '',
    computer_id      TEXT NOT NULL DEFAULT '',
    last_message_ms  INTEGER NOT NULL DEFAULT 0,
    speed            TEXT NOT NULL DEFAULT '',
    started_by       TEXT NOT NULL DEFAULT '',
    build_mode       TEXT NOT NULL DEFAULT '',
    cleared_seq      INTEGER NOT NULL DEFAULT 0,
    cloud_repo       TEXT NOT NULL DEFAULT '',
    cloud_branch     TEXT NOT NULL DEFAULT '',
    pending_move     TEXT NOT NULL DEFAULT '',
    conversation_on  TEXT NOT NULL DEFAULT '',
    cli_title        TEXT NOT NULL DEFAULT '',
    forked_from      TEXT NOT NULL DEFAULT '',
    pending_handover TEXT NOT NULL DEFAULT '',
    permission_ladder TEXT NOT NULL DEFAULT '',
    permission_picked TEXT NOT NULL DEFAULT '',
    own_mode TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS agent_chat_events (
    session_id  TEXT NOT NULL,
    seq         INTEGER NOT NULL,
    ts_ms       INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    payload     TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);
CREATE TABLE IF NOT EXISTS agent_chat_permission_overrides (
    session_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_chat_thread_owners (
    session_id     TEXT PRIMARY KEY,
    owner_session  TEXT NOT NULL,
    owner_agent    TEXT NOT NULL DEFAULT '',
    owner_name     TEXT NOT NULL DEFAULT '',
    created_ms     INTEGER NOT NULL,
    state          TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_agent_chat_sessions_updated
    ON agent_chat_sessions(updated_ms DESC);
CREATE INDEX IF NOT EXISTS idx_agent_chat_events_user_msg
    ON agent_chat_events(session_id, ts_ms)
    WHERE kind = 'user_message';
CREATE INDEX IF NOT EXISTS idx_agent_chat_events_text_search
    ON agent_chat_events(session_id, seq)
    WHERE kind IN ('user_message', 'agent_message', 'assistant_text');
CREATE TABLE IF NOT EXISTS jarvis_chat_selection (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    provider    TEXT NOT NULL,
    model       TEXT NOT NULL DEFAULT '',
    effort      TEXT NOT NULL DEFAULT '',
    account_id  TEXT NOT NULL DEFAULT ''
);
-- Restart durability: what the person decided or is waiting for must outlive
-- the process. "Always allow" choices and narrow rules, per chat and per kind
-- (``bag``); the entry is the tool name or a JSON rule.
CREATE TABLE IF NOT EXISTS agent_chat_approval_memory (
    session_id  TEXT NOT NULL,
    bag         TEXT NOT NULL,
    entry       TEXT NOT NULL,
    PRIMARY KEY (session_id, bag, entry)
);
-- Messages waiting behind a running turn (send_queue.py): the full payload, so a
-- restart re-enqueues them. The ``message_queued`` notice stays the visible
-- receipt; this row is removed when its ``message_dequeued`` notice is posted.
CREATE TABLE IF NOT EXISTS agent_chat_queued_messages (
    queue_id    TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL,
    payload     TEXT NOT NULL,
    queued_ms   INTEGER NOT NULL
);
-- Voice turns already filed into a chat: the unique id is the dedup, so a
-- turn delivered twice across a restart or reconnect is never shown twice.
CREATE TABLE IF NOT EXISTS agent_chat_voice_turns (
    voice_turn_id  TEXT PRIMARY KEY,
    session_id     TEXT NOT NULL,
    ts_ms          INTEGER NOT NULL
);
-- Requests whose delegates still work (parked_work.py): rebuilt on boot so
-- "I will tell you when the agents are done" survives a restart.
CREATE TABLE IF NOT EXISTS agent_chat_parked_work (
    session_id  TEXT NOT NULL,
    turn_id     TEXT NOT NULL,
    request     TEXT NOT NULL DEFAULT '',
    original    TEXT NOT NULL DEFAULT '',
    work        TEXT NOT NULL DEFAULT '[]',
    delivered   TEXT NOT NULL DEFAULT '[]',
    results     TEXT NOT NULL DEFAULT '[]',
    reported    INTEGER NOT NULL DEFAULT 0,
    created_ms  INTEGER NOT NULL,
    PRIMARY KEY (session_id, turn_id)
);
-- The lead's one endless conversation: the chat session that every
-- typed turn, voice call, agent report and notice of the lead lands in.
CREATE TABLE IF NOT EXISTS jarvis_lead_session (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    session_id  TEXT NOT NULL
);
-- Side threads (side_threads.py): a message sent while the conversation's turn
-- was still working is answered in a session of its own. The row names the
-- conversation it belongs to and keeps it out of every chat list; ``status``
-- is ``running`` until its ``side_thread_finished`` notice is posted.
CREATE TABLE IF NOT EXISTS agent_chat_side_threads (
    session_id      TEXT PRIMARY KEY,
    parent_session  TEXT NOT NULL,
    request         TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'running',
    created_ms      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_chat_side_threads_parent
    ON agent_chat_side_threads(parent_session, status);
-- Verified pull requests a coding thread opened (and their last known GitHub
-- status), persisted so sidebar icons survive restarts, cache eviction, branch
-- deletion and CLI transcript rotation. Only pull requests proven to belong
-- to the thread are stored.
CREATE TABLE IF NOT EXISTS agent_chat_thread_prs (
    session_id  TEXT NOT NULL,
    repo        TEXT NOT NULL,
    number      INTEGER NOT NULL,
    url         TEXT NOT NULL,
    branch      TEXT NOT NULL DEFAULT '',
    state       TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL DEFAULT '',
    additions   INTEGER NOT NULL DEFAULT 0,
    deletions   INTEGER NOT NULL DEFAULT 0,
    status_json TEXT NOT NULL DEFAULT '{}',
    updated_ms  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (session_id, repo, number)
);
"""
