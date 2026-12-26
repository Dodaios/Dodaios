"""Receive newly published local work from the host's read-only event log.

Only typed creation receipts may open a project export. A rendered image
must have a canonical host archive address and be bound to the same event
or session. Neither a shell argument nor arbitrary assistant prose is a path.
"""

from __future__ import annotations

from collections import deque
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
import time

from station import artifacts
from station.impressions import MAX_IMAGE
from station.live_files import read_local
from station.objects import MAX_BYTES
from station.observation import (
    _AGENTS,
    _EVENT_FIELDS,
    _SHELL,
    _TAIL,
    _TURN,
    _WRITE,
    _absolute,
    _bare,
    _decoded,
    _headers,
    _key,
    _mentions,
    _number,
    _outcome,
    _relative,
    _safe,
    _tail_gap,
    _text,
    _workspace_roots,
    _write_pairs,
    confirmed_location,
    confirmed_paths,
)

LOG = logging.getLogger(__name__)
_MESH = {"obj", "glb", "stl"}
_ATTEST = re.compile(
    r"^CANOPY_EXPORT ((?:[0-9a-f]{16}){1,2}\.(glb|obj|stl|png|jpg|jpeg|webp)) ([a-f0-9]{64})\r?$",
    re.M,
)


def _proofs(output):
    """Keep only the receipt syntax. No command, output text or file paths."""
    if (
        not isinstance(output, str)
        or len(output) > 262144
        or "CANOPY_EXPORT " not in output
    ):
        return "[]"
    from itertools import islice

    return json.dumps([m.groups() for m in islice(_ATTEST.finditer(output), 6)])


_GENERATE = {
    "imagegen",
    "generateimage",
    "generateimages",
    "imagegeneration",
    "imagegenerationcall",
    "createimage",
    "editimage",
    "imageedit",
    "renderimage",
    "texttoimage",
    "imagetool",
    "imagegenerate",
}
_BLOB = re.compile(
    r"(?<![\w/])(/api/outputs/chat-media-([a-f0-9]{24})/files/tasks/chat/artifacts/files/media\.(png|jpe?g|webp)/download)(?:\?disposition=inline)?(?=[\s\"')\]}]|$)"
)
_NATIVE = re.compile(r"generated-image-([a-f0-9]{20})")
_CLOCK = re.compile(
    r"/api/outputs/(\d{8}T\d{6}__generated-image__([a-f0-9]{16}))/files/tasks/chat/artifacts/files/generated-image\.png/download"
)
_WINDOW_MS = 15 * 60 * 1000
_INCOMPLETE = frozenset(
    """truncated istruncated clipped isclipped partial incomplete error iserror
    cancelled canceled aborted dryrun preview proposed inputtruncated outputtruncated""".split()
)


@dataclass(frozen=True, slots=True)
class Output:
    owner: str
    receipt: str
    key: str
    format: str
    body: bytes


def _unique_load(raw):
    try:
        return json.loads(raw, object_pairs_hook=artifacts._unique)
    except (ValueError, TypeError, RecursionError):
        return None


def _generator_output(call, result):
    """Only generation receipts can attest which images were just archived."""
    if not isinstance(result, dict):
        return None
    for envelope in (call, result):
        if any(
            value is not False
            and value is not None
            and key.lower().replace("_", "") in _INCOMPLETE
            for key, value in envelope.items()
        ):
            return None
    fields = {"image_mode", "image_urls"}
    if fields.intersection(call) or fields.intersection(result):
        # A tool may mention an earlier reference in its ordinary output.
        # The host adds this list after archiving new bytes for this event.
        urls = result.get("image_urls")
        if (
            call.get("image_mode", "generate") != "generate"
            or "image_urls" in call
            or result.get("image_mode") != "generate"
            or not isinstance(urls, list)
            or not 1 <= len(urls) <= 128
            or not all(isinstance(url, str) and _BLOB.fullmatch(url) for url in urls)
        ):
            return None
        return "\n".join(urls)
    # Older hosts provide the generated archive link only in the result body.
    output = result.get("output")
    if isinstance(output, (dict, list)):
        return json.dumps(output, ensure_ascii=False)
    return output


def _media(rootset, sid, identifier, payload, since, until):
    """Recognize the two locally archived, completed image envelopes."""
    if not isinstance(payload, str) or len(payload) > 262144:
        return
    if identifier:
        marker = _NATIVE.fullmatch(identifier)
        found = _CLOCK.search(payload)
        if not marker or not found or found[2] != marker[1][:16]:
            return
        url = found[0]
        if payload not in (
            f"![generated-image.png]({url}?disposition=inline)\n\n[generated-image.png]({url})",
            f"![generated-image.png]({url}?disposition=inline)",
        ):
            return
        for root in rootset:
            body = read_local(
                root,
                found[1] + "/tasks/chat/artifacts/files/generated-image.png",
                MAX_IMAGE,
                since=since,
                until=until,
            )
            if body and body.startswith(b"\x89PNG\r\n\x1a\n"):
                yield "png", body
                return
        return
    seen = set()
    for match in _BLOB.finditer(payload):
        digest, extension = match[2], match[3]
        if digest in seen:
            continue
        if len(seen) >= 4:
            break
        seen.add(digest)
        for root in rootset:
            path = f"chat-media-{digest}/tasks/chat/artifacts/files/media.{extension}"
            body = read_local(root, path, MAX_IMAGE, since=since, until=until)
            if not body:
                continue
            h = hashlib.sha256(sid.encode("utf-8"))
            h.update(body)
            if h.hexdigest()[:24] == digest:
                yield ("jpg" if extension == "jpeg" else extension), body
                break


def _uncontested(db, sid, event, call, links, remote):
    """Keep only files whose last local writer is the exact current call.

    The file's timestamp may match two saves milliseconds apart. Check the
    same transaction as the positive receipt, including pending and failed
    writes. Only their names can veto a candidate. They never grant access.
    """
    if not links:
        return {}
    recent = db.execute(
        """SELECT session_id, cwd, cleared_seq,
            (SELECT max(seq) FROM agent_chat_events e WHERE e.session_id=s.session_id) AS high
           FROM agent_chat_sessions s WHERE surface='agent' AND updated_ms>=?"""
        + remote
        + " ORDER BY updated_ms DESC, session_id LIMIT ?",
        (call["ts_ms"] - 2500, _AGENTS + 1),
    )
    matched = False
    for index, neighbor in enumerate(recent):
        if index >= _AGENTS:
            return {}  # A partial roster cannot establish unique ownership.
        same = neighbor["session_id"] == sid
        if not same and _tail_gap(db, neighbor, call["ts_ms"]):
            return {}  # An excluded peer event may be a newer save.
        for begin, end, tool, _ in _write_pairs(db, neighbor):
            if same and begin and begin["seq"] == call["seq"]:
                if not end or end["seq"] != event["seq"]:
                    return {}
                matched = True
                continue
            if end:
                finished = _number(end["ts_ms"])
                earlier = end["seq"] < call["seq"] if same else finished < call["ts_ms"]
                if earlier and 0 < finished < event["ts_ms"]:
                    continue
            if not begin:
                return {}
            for target in tuple(links):
                if _mentions(db, neighbor, begin, end, tool, target):
                    del links[target]
            if not links:
                return {}
    return links if matched else {}


def _editor_exports(db, session, event, call, tool, supplied, registered, remote):
    sid = session["session_id"]
    cwd = _text(session["cwd"])
    root = _absolute(cwd.rstrip("/\\"))
    permitted = tuple(
        set(supplied).union(
            registered.get(root, ()), (root,) if root in registered else ()
        )
    )
    at = event["ts_ms"]
    receipt = (
        confirmed_paths(db, sid, call["seq"], event["seq"])
        if tool in {"edit", "filechange"}
        else None
    )
    if receipt and 0 < receipt[0] <= at:
        links = {}
        for path, op in receipt[1].items():
            fmt = Path(path).suffix.lower().removeprefix(".")
            if fmt not in _MESH:
                continue
            link = confirmed_location(path, cwd, permitted)
            if not link:
                continue
            target = _absolute(str(link[0] / link[1]))
            if target:
                # Two names for the same file within one edit are ambiguous.
                links[target] = (
                    (fmt, link)
                    if target not in links and op in ("add", "update")
                    else None
                )
        unique = {key: pair for key, pair in links.items() if pair is not None}
        approved = _uncontested(db, sid, event, call, unique, remote)
        for fmt, link in approved.values():
            raw = read_local(*link, MAX_BYTES, since=receipt[0] - 2500, until=at + 250)
            if raw:
                yield fmt, raw
        return
    # Whole document tool writes can contain the final model in their own
    # receipt. This path never looks up an arbitrary name on disk.
    args = _unique_load(call["payload"])
    if not isinstance(args, dict):
        return
    try:
        document = artifacts._source(tool, args.get("input"))
    except (TypeError, ValueError, KeyError):
        return
    if not document:
        return
    name = document[0]
    relative = _relative(name, cwd)
    if not relative or Path(relative).suffix.lower() != ".obj":
        return

    def matches(other):
        return _relative(other, cwd) == relative

    params = dict(sid=sid, call=call["seq"], receipt=event["seq"], tool=tool)
    text = artifacts.source(db, params, matches)
    if text and artifacts.suitable("obj", text, _safe):
        yield "obj", text.encode("utf-8")


class Deliveries:
    """Bounded, per-open-station cursor over newly arrived output events."""

    def __init__(
        self,
        data,
        workspaces=(),
        *,
        linked=None,
        since_ms=None,
        outputs=None,
        incoming=None,
    ):
        data = Path(data).absolute()
        self.file = data / "agent_chat.db"
        self.incoming = incoming
        self.roots = _workspace_roots(list(workspaces))
        self.linked = {
            _absolute(str(k)): _workspace_roots(list(v))
            for k, v in (linked or {}).items()
            if _absolute(str(k))
        }
        self.since = since_ms if since_ms is not None else int(time.time() * 1000)
        self.outputs = (
            tuple(outputs)
            if outputs is not None
            else (
                data / "jarvis-agent-outputs",
                data.parent.parent / "jarvis-agent-outputs",
                data.parent.parent / "sub-agents-outputs",
            )
        )
        self.cursor = None
        self.pending = deque()
        self.backlog = deque()

    def suspend(self):
        self.cursor = None
        self.pending.clear()
        self.backlog.clear()
        self.since = int(time.time() * 1000)

    def poll(self):
        if self.pending:
            return self.pending.popleft()
        if (
            self.file.drive.startswith("\\\\")
            or self.file.is_symlink()
            or not self.file.is_file()
        ):
            return None
        try:
            with closing(
                sqlite3.connect(self.file.as_uri() + "?mode=ro", uri=True, timeout=0.06)
            ) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA temp_store=MEMORY")
                db.create_function(
                    "shell_tool", 1, lambda value: False, deterministic=True
                )
                db.create_function(
                    "shell_label", 1, lambda value: "", deterministic=True
                )
                db.create_function(
                    "production_tool",
                    1,
                    lambda name: _bare(name) in _WRITE | _GENERATE,
                    deterministic=True,
                )
                db.create_function(
                    "export_tool",
                    1,
                    lambda name: _bare(name) in _SHELL,
                    deterministic=True,
                )
                db.create_function("export_proofs", 1, _proofs, deterministic=True)
                db.create_function("patch_headers", 1, _headers, deterministic=True)
                db.execute("BEGIN")
                return self._poll(db)
        except (
            OSError,
            ValueError,
            sqlite3.Error,
            TypeError,
            OverflowError,
            RecursionError,
        ) as err:
            LOG.debug("No eligible studio export (%s)", type(err).__name__)
            return None

    def _poll(self, db):
        now = int(time.time() * 1000)
        if not self.backlog:
            high = (
                db.execute("SELECT max(rowid) FROM agent_chat_events").fetchone()[0]
                or 0
            )
            if self.cursor is None or high < self.cursor:
                self.cursor = max(0, high - 512)
            if high <= self.cursor:
                return None
            until = min(high, self.cursor + 512)
            rows = db.execute(
                """
            SELECT rowid AS ordinal,session_id,seq,ts_ms,kind FROM agent_chat_events
            WHERE rowid>? AND rowid<=? AND ts_ms BETWEEN ? AND ?
             AND kind IN ('tool_result','assistant_text') AND length(CAST(payload AS BLOB))<262144
             AND (instr(payload,'generated-image-') OR kind='tool_result')
            ORDER BY rowid""",
                (self.cursor, until, max(self.since, now - _WINDOW_MS), now + 3000),
            ).fetchall()
            self.cursor = until
            self.backlog.extend(rows)
        if not self.backlog:
            return None
        columns = {
            row["name"] for row in db.execute("PRAGMA table_info(agent_chat_sessions)")
        }
        for _ in range(min(32, len(self.backlog))):
            event = self.backlog[0]
            if now - event["ts_ms"] > _WINDOW_MS:
                self.backlog.popleft()
                continue
            batch = []
            total = 0
            try:
                for product in self._products(db, event, columns):
                    total += len(product.body)
                    if total > MAX_BYTES or len(batch) >= 6:
                        break
                    batch.append(product)
            except (
                TypeError,
                ValueError,
                RecursionError,
                OverflowError,
                sqlite3.DataError,
                sqlite3.ProgrammingError,
            ):
                batch.clear()  # A malformed receipt cannot block subsequent work.
            self.backlog.popleft()
            if batch:
                self.pending.extend(batch[1:])
                return batch[0]
        return None

    def _products(self, db, event, columns):
        sid = event["session_id"]
        seq = event["seq"]
        row = db.execute(
            """SELECT CASE WHEN kind='assistant_text' THEN payload
            ELSE json_object('turn_id',json_extract(payload,'$.turn_id'),
                    'agent_id',json_extract(payload,'$.agent_id'),
                    'call_id',json_extract(payload,'$.call_id')) END,
                    CASE WHEN kind='tool_result' AND instr(payload,'CANOPY_EXPORT ') THEN
                    export_proofs(json_extract(payload,'$.output')) ELSE '[]' END
           FROM agent_chat_events
           WHERE session_id=? AND seq=? AND rowid=? AND ts_ms=? AND kind=?
           AND length(CAST(payload AS BLOB))<262144 AND json_valid(payload)
           AND ((kind='assistant_text' AND json_extract(payload,'$.message_id') LIKE 'generated-image-%')
                OR json_type(payload,'$.is_error')='false')""",
            (sid, seq, event["ordinal"], event["ts_ms"], event["kind"]),
        ).fetchone()
        if not row:
            return
        data = _unique_load(row[0])
        if (
            not isinstance(data, dict)
            or not _text(data.get("turn_id"))
            or (
                data.get("agent_id") is not None
                and not isinstance(data["agent_id"], str)
            )
        ):
            return
        tool = None
        if event["kind"] == "tool_result":
            call_id = _text(data.get("call_id"))
            if not call_id:
                return
            # Find this tool without consulting shell result text or parsing
            # arbitrary display messages as storage paths.
            call = db.execute(
                """SELECT seq,CASE WHEN production_tool(json_extract(payload,'$.name')) THEN payload
                WHEN export_tool(json_extract(payload,'$.name')) THEN json_object('name','shell') END AS payload,ts_ms FROM agent_chat_events
                WHERE session_id=? AND seq<? AND seq>=? AND kind='tool_call'
                AND length(CAST(payload AS BLOB))<262144 AND json_valid(payload)
                AND json_extract(payload,'$.call_id')=?
                AND coalesce(json_extract(payload,'$.agent_id'),'')=?
                AND json_extract(payload,'$.turn_id')=?
                ORDER BY seq DESC LIMIT 1""",
                (
                    sid,
                    seq,
                    max(0, seq - _TAIL),
                    call_id,
                    _text(data.get("agent_id")),
                    data.get("turn_id"),
                ),
            ).fetchone()
            if not call or not 0 < _number(call["ts_ms"]) <= _number(event["ts_ms"]):
                return
            origin = _unique_load(call["payload"])
            if not isinstance(origin, dict):
                return
            tool = _bare(origin.get("name"))
            if tool in _SHELL:
                if self.incoming is None or row[1] == "[]":
                    return
            elif tool not in _GENERATE and tool not in _WRITE:
                return
            if tool in _WRITE and not any(
                suffix in call["payload"].lower() for suffix in (".glb", ".obj", ".stl")
            ):
                return
            status = db.execute(
                _EVENT_FIELDS + " FROM agent_chat_events WHERE session_id=? AND seq=?",
                (sid, seq),
            ).fetchone()
            fields = _decoded(status["meta"])
            if not isinstance(fields, list) or _outcome(fields[4]) != "done":
                return
            # A reused identifier can point a result at another agent tool.
            # Require just this invocation and this result in the bounded
            # neighborhood for the same turn and actor.
            count = db.execute(
                """SELECT count(*) FROM agent_chat_events
                WHERE session_id=? AND seq>=? AND seq<=? AND kind IN ('tool_result','tool_call')
                AND json_valid(payload) AND json_extract(payload,'$.call_id')=?
                AND coalesce(json_extract(payload,'$.agent_id'),'')=?
                AND json_extract(payload,'$.turn_id')=?""",
                (
                    sid,
                    max(0, seq - _TAIL),
                    seq + _TAIL,
                    call_id,
                    _text(data.get("agent_id")),
                    data.get("turn_id"),
                ),
            ).fetchone()[0]
            if count != 2:
                return
        elif not _NATIVE.fullmatch(_text(data.get("message_id"))):
            return
        remote = "".join(
            f" AND coalesce({field},'')=''"
            for field in ("computer_id", "cloud_repo")
            if field in columns
        )
        session = db.execute(
            "SELECT session_id,cwd,cleared_seq FROM agent_chat_sessions WHERE session_id=? AND surface='agent'"
            + remote,
            (sid,),
        ).fetchone()
        if not session:
            return
        turn = db.execute(_TURN, (sid, _number(session["cleared_seq"]))).fetchone()
        meta = _decoded(turn["meta"]) if turn else None
        if (
            not isinstance(meta, list)
            or not meta[0]
            or meta[0] != data.get("turn_id")
            or seq <= turn["seq"]
        ):
            return
        if tool and call["seq"] <= turn["seq"]:
            return
        child = _text(data.get("agent_id"))
        person = _key(sid, meta[0], child) if child else _key(sid)
        ticket = _key(_key("work", sid, meta[0], str(turn["seq"])), child)
        at = event["ts_ms"]
        if not tool:
            payload = _media(
                self.outputs,
                sid,
                data["message_id"],
                data.get("text"),
                at - 120000,
                at + 1500,
            )
        elif tool in _SHELL:

            def attested():
                for name, fmt, digest in json.loads(row[1]):
                    raw = read_local(
                        self.incoming,
                        name,
                        MAX_BYTES if fmt in _MESH else MAX_IMAGE,
                        since=max(call["ts_ms"] - 2500, at - _WINDOW_MS),
                        until=at + 1500,
                    )
                    if raw and hashlib.sha256(raw).hexdigest() == digest:
                        yield ("jpg" if fmt == "jpeg" else fmt), raw

            payload = attested()
        elif tool in _GENERATE:
            raw_result = db.execute(
                "SELECT payload FROM agent_chat_events WHERE session_id=? AND seq=?",
                (sid, seq),
            ).fetchone()[0]
            output = _generator_output(origin, _unique_load(raw_result))
            payload = _media(
                self.outputs, sid, None, output, call["ts_ms"] - 2500, at + 1500
            )
        else:
            payload = _editor_exports(
                db, session, event, call, tool, self.roots, self.linked, remote
            )
        for index, (fmt, raw) in enumerate(payload):
            yield Output(person, ticket, _key(ticket, str(seq), str(index)), fmt, raw)
