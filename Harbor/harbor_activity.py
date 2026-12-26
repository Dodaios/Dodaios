"""Read the shared agent event vocabulary without starting a runner."""

import json
import re
import sqlite3
import time
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "dodaios/ui/web/frontend/src/assets"


def marks():
    registry = (ASSETS.parent / "components/agentic/AgentMark.tsx").read_text(encoding="utf-8")
    imports = dict(re.findall(r'import (\w+) from "@/assets/([^"]+\.svg)\?url"', registry))
    return {
        key: ASSETS / imports[var]
        for key, var in re.findall(r'"?([\w-]+)"?: \{ url: (\w+), ground:', registry)
        if var in imports
    }


MARKS = marks()


def identity(runner):
    return next((key for key in MARKS if key in runner or runner == key.split("-")[0]), "")


def artifacts(args):
    if not isinstance(args, dict):
        return []
    paths = [
        args.get(k) for k in ("path", "Path", "file_path", "filePath", "target_file", "TargetFile")
    ]
    for value in args.values():
        if isinstance(value, str):
            paths.extend(re.findall(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", value, re.M))
    for key in ("command", "CommandLine", "cmd"):
        command = args.get(key)
        if isinstance(command, str):
            paths.extend(
                re.findall(
                    r"(?<![\w.-])([\w-]+\.(?:py|tsx?|jsx?|css|html|rs|go|cpp|h|md|json|cs|sql|vue))\b",
                    command,
                    re.I,
                )
            )
    return [p.replace("\\", "/").split("/")[-1][:80] for p in paths if isinstance(p, str) and p]


def fold(row, events, now):
    sid, title, provider, runtime, updated, parent = row
    runner = runtime or provider
    files, children, messages = {}, {}, {}
    tool = ""
    state = "rest"
    sender = ""
    for stamp, kind, payload in events:
        data = json.loads(payload)
        if kind == "turn_started":
            runner = data.get("runner") or data.get("provider") or runner
            state = "active"
            tool = ""
            files.clear()
            children.clear()
        elif kind == "agent_message" and data.get("sender_kind") != "user":
            if now - stamp < 45_000 and data.get("status") != "failed":
                sender = data.get("sender_id") or ""
            messages[data.get("message_id")] = [
                str(data.get("sender_name") or "")[:45],
                data.get("status"),
            ]
        elif kind == "agent_message_status" and data.get("message_id") in messages:
            messages[data["message_id"]][1] = data.get("status")
        elif kind == "turn_finished":
            state = "rest" if data.get("status") != "error" else "error"
        elif kind.endswith("_required"):
            state = "waiting"
        elif kind.endswith("_resolved"):
            state = "active"
        elif kind == "tool_call":
            tool = str(data.get("name") or "")[:55]
            for name in artifacts(data.get("input")):
                files[name] = tool
        elif kind == "subagent_started":
            children[data.get("agent_id")] = str(data.get("description") or "")[:90]
        elif kind == "subagent_finished":
            children.pop(data.get("agent_id"), None)
        updated = max(stamp, updated)
    if state == "active" and now - updated > 600_000:
        state = "stale"
    return dict(
        id=sid,
        title=title[:110],
        runner=runner,
        mark=identity(runner) or identity(provider),
        state=state,
        tool=tool,
        files=list(files.items())[-12:],
        children=list(children.values()),
        sender=sender,
        messages=list(messages.values())[-3:],
        parent=parent,
        updated=updated,
    )


def snapshot(path):
    now = int(time.time() * 1000)
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.3)
    try:
        rows = db.execute(
            "SELECT session_id,title,provider,runtime,updated_ms,forked_from "
            "FROM agent_chat_sessions WHERE surface IN ('agent','jarvis','side','society') "
            "ORDER BY updated_ms DESC LIMIT 48"
        ).fetchall()
        agents = []
        for row in rows:
            if len(agents) >= 6 and row[4] < now - 600_000:
                break
            start = db.execute(
                "SELECT seq,ts_ms,kind,payload FROM agent_chat_events WHERE session_id=? "
                "AND seq > (SELECT cleared_seq FROM agent_chat_sessions WHERE session_id=?) "
                "AND kind='turn_started' ORDER BY seq DESC LIMIT 1",
                (row[0], row[0]),
            ).fetchone()
            events = db.execute(
                "SELECT ts_ms,kind,payload FROM agent_chat_events WHERE session_id=? "
                "AND seq > (SELECT cleared_seq FROM agent_chat_sessions WHERE session_id=?) "
                "AND kind IN ('turn_started','turn_finished','tool_call','subagent_started',"
                "'agent_message','agent_message_status','subagent_finished',"
                "'approval_required','approval_resolved','question_required',"
                "'question_resolved') ORDER BY seq DESC LIMIT 100",
                (row[0], row[0]),
            ).fetchall()
            if start and len(events) == 100 and not any(e[1] == "turn_started" for e in events):
                events.append(start[1:])
            agents.append(fold(row, reversed(events), now))
        return sorted(agents, key=lambda a: a["state"] not in ("active", "waiting"))
    finally:
        db.close()
