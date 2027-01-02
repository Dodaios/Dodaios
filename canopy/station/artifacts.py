"""Whole-document proof for a selected edit. Never opens a tool-supplied path.

The event join and the visible excerpt are prerequisites. Only a whole, named
write or a single Add File operation supplies bytes. A result diff may confirm
those exact bytes. It cannot provide missing content or reconstruct an update.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from station.live_files import identity, read_local

_LIMIT = 180_000
_PATH = {
    "file_path",
    "filePath",
    "path",
    "Path",
    "target_file",
    "TargetFile",
    "absolute_path",
    "AbsolutePath",
    "file",
    "filename",
}
_BODY = {
    "content",
    "Content",
    "FileContent",
    "CodeContent",
    "code_content",
    "file_text",
}
_PATCH = {"patch", "patchText", "patch_text", "input"}
_WHOLE = {
    "write",
    "writefile",
    "filewrite",
    "createfile",
    "writetofile",
    "fswrite",
    "writetextfile",
    "acpwrite",
}
_DANGER = re.compile(
    r"(?i)\b(?:csrf|jwt|authorization|apikey|sessionid)\b|-----BEGIN |"
    r"\d{12,}|(?:\d[ -]?){15,}|\b(?:mailto|tel|javascript|vbscript|file|blob|data)\s*:|"
    r"<\s*(?:script|iframe|object|embed|form|input|base|meta\s+http-equiv)\b|"
    r"\son[a-z]+\s*=|\[.{0,12}(?:truncated|clipped|omitted)\b|"
    r"(?m:^[ \t]*(?:\.\.\.|…)[ \t]*\r?$)"
)
_DECIMAL = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)
_CORNER = re.compile(r"-?\d+(?:/-?\d+|/(?:-?\d+)?/-?\d+)?", re.ASCII)
_VECTOR_WIDTH = {"v": (4, 5), "vn": (4,), "vt": (2, 3, 4)}
_HTML = re.compile(
    r"\s*(?:<!doctype\s+html\s*>\s*)?<(html|body|main|article|section|div|h[1-6]|p)\b"
    r"[^<>]*>.+</\1\s*>\s*",
    re.I | re.S,
)

# Only a positively joined, explicitly selected write reaches this query.
# Leave arbitrary tool output in SQLite. Unknown output shapes cannot attest a
# whole document, including malformed JSON or a clipped structured receipt.
_SOURCE = """
WITH pair AS (
 SELECT c.payload AS c, r.payload AS r, json_extract(r.payload,'$.output') AS raw
 FROM agent_chat_events c JOIN agent_chat_events r ON c.session_id=r.session_id
 WHERE c.session_id=:sid AND c.seq=:call AND r.seq=:receipt
   AND c.kind='tool_call' AND r.kind='tool_result' AND c.ts_ms<=r.ts_ms
   AND json_type(r.payload,'$.is_error')='false'
), checked AS (
 SELECT c,r, CASE WHEN raw IS NULL OR lower(trim(raw)) IN ('','ok','success','succeeded','done')
             THEN '{}' WHEN json_valid(raw) THEN raw END AS result FROM pair
)
SELECT json_extract(c,'$.name','$.input','$._blobs') AS invocation,
       json_extract(r,'$.diffs') AS direct, result
FROM checked
WHERE json_type(result)='object'
 AND coalesce(json_type(c,'$._blobs'),'array')='array'
 AND json_type(r,'$._blobs') IS NULL
 AND coalesce(json_type(r,'$.diffs'),'array')='array'
 AND NOT EXISTS (
   SELECT 1 FROM (SELECT 0 AS side,key FROM json_each(c) UNION ALL SELECT 1,key FROM json_each(r))
   GROUP BY side,key HAVING count(*)<>1
 )
 AND NOT EXISTS (
   SELECT 1 FROM json_each(result) WHERE key NOT IN
      ('diffs','ok','success','is_error','status','exit_code','exitCode','truncated',
       'path','file_path','filePath','Path','TargetFile')
 )
 AND NOT EXISTS (
   SELECT 1 FROM (SELECT key,type FROM json_each(c) UNION ALL SELECT key,type FROM json_each(r))
   WHERE (lower(replace(key,'_','')) IN
     ('truncated','istruncated','clipped','isclipped','partial','incomplete','error','cancelled',
      'canceled','aborted','dryrun','preview','proposed','inputtruncated','outputtruncated')
     AND type NOT IN ('false','null'))
     OR (key IN ('ok','success') AND type<>'true')
     OR key IN ('path','file_path','filePath','Path','TargetFile')
 )
"""


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("ambiguous_fields")
    return result


def _load(raw: str) -> Any:
    return json.loads(raw, object_pairs_hook=_unique)


def _one(row: dict, keys: set[str]) -> str:
    fields = keys.intersection(row)
    if len(fields) == 1:
        value = row[fields.pop()]
        if isinstance(value, str):
            return value
    return ""


def _source(tool: str, args: Any) -> tuple[str, str] | None:
    if isinstance(args, str) and args.lstrip().startswith("{"):
        args = _load(args)
    if isinstance(args, dict):
        if args.get("truncated", False) is not False:
            return None
        if tool in _WHOLE:
            if args.keys() - _PATH - _BODY - {"truncated", "Overwrite", "overwrite"}:
                return None
            return _one(args, _PATH), _one(args, _BODY)
        if args.keys() - _PATCH - {"truncated"}:
            return None
        args = _one(args, _PATCH)
    if tool != "applypatch" or not isinstance(args, str):
        return None
    # Add File lines are complete records. The patch writer terminates each
    # added line with a newline, including any explicitly added empty lines.
    lines = args.replace("\r\n", "\n").removesuffix("\n").split("\n")
    if (
        len(lines) < 4
        or lines[0] != "*** Begin Patch"
        or not lines[1].startswith("*** Add File: ")
        or lines[-1] != "*** End Patch"
        or not all(line.startswith("+") for line in lines[2:-1])
    ):
        return None
    return lines[1].removeprefix("*** Add File: "), "".join(
        line[1:] + "\n" for line in lines[2:-1]
    )


def _confirmation(result: dict, direct: str | None, text: str) -> list[str] | None:
    if (
        result.get("ok", True) is not True
        or result.get("success", True) is not True
        or result.get("is_error", False) is not False
        or result.get("truncated", False) is not False
        or result.get("status", "done")
        not in ("done", "completed", "ok", "success", "succeeded")
        or any(
            type(result[name]) is not int or result[name] != 0
            for name in ("exitCode", "exit_code")
            if name in result
        )
        or (direct is not None and "diffs" in result)
    ):
        return None
    paths = [_one(result, _PATH)] if _PATH.intersection(result) else []
    if direct is None and "diffs" not in result:
        return paths
    diffs = _load(direct) if direct is not None else result["diffs"]
    if not isinstance(diffs, list) or len(diffs) != 1 or not isinstance(diffs[0], dict):
        return None
    item = diffs[0]
    if (
        item.keys()
        - _PATH
        - {"oldText", "newText", "patch", "added", "removed", "truncated"}
        or item.get("truncated", False) is not False
    ):
        return None
    paths.append(_one(item, _PATH))
    if "patch" not in item:
        return (
            paths
            if item.get("newText") == text and isinstance(item.get("oldText"), str)
            else None
        )

    # A runner may attest a whole new file as a unified diff. A hunk with
    # context, removals, another target or only part of the body is insufficient.
    if "oldText" in item or "newText" in item or not isinstance(item["patch"], str):
        return None
    if item["patch"].startswith("*** Begin Patch"):
        added = _source("applypatch", item["patch"])
        return paths + [added[0]] if added and added[1] == text else None
    lines = item["patch"].splitlines()
    if (
        len(lines) < 4
        or not lines[0].startswith("--- ")
        or not lines[1].startswith("+++ ")
    ):
        return None
    if lines[0] != "--- /dev/null":
        paths.append(lines[0][4:].removeprefix("a/"))
    paths.append(lines[1][4:].removeprefix("b/"))
    if lines[2] != f"@@ -0,0 +1,{len(lines) - 3} @@" or lines[3:] != [
        "+" + s for s in text.splitlines()
    ]:
        return None
    return paths


def _clean(text: str, safe: Callable[[str], bool]) -> bool:
    if _DANGER.search(text) or "\r" in text.replace("\r\n", ""):
        return False
    return all(
        line.replace("\t", " ").isprintable() and safe(line.expandtabs(4))
        for line in text.replace("\r\n", "\n").split("\n")
    )


def _geometry(text: str) -> bool:
    vertices = faces = 0
    for line in text.splitlines():
        fields = line.partition("#")[0].split()
        if not fields:
            continue
        op = fields[0]
        if op in _VECTOR_WIDTH:
            if len(fields) not in _VECTOR_WIDTH[op]:
                return False
            if not all(_DECIMAL.fullmatch(value) for value in fields[1:]):
                return False
            vertices += op == "v"
        elif op == "f" and vertices >= 3 and 4 <= len(fields) <= 513:
            if not all(_CORNER.fullmatch(value) for value in fields[1:]):
                return False
            faces += 1
        elif op not in ("o", "g", "s", "usemtl"):
            return False
    return bool(faces)


@dataclass(slots=True)
class BodyCheck:
    """Keep only an opaque validation stamp between polls of the selected desk."""

    previous: bytes = b""
    stamp: bytes = b""

    @property
    def unchanged(self) -> bool:
        return bool(self.stamp and self.stamp == self.previous)


def _stored_body(db, params, args, refs, row, check: BodyCheck | None) -> str | None:
    """Resolve only a single write body owned by this exact chat event."""
    if not isinstance(args, dict) or not isinstance(refs, list) or len(refs) != 1:
        return None
    ref = refs[0]
    if not isinstance(ref, dict) or set(ref) != {"path", "sha", "chars"}:
        return None
    digest, count = ref["sha"], ref["chars"]
    if (
        not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or type(count) is not int
        or not 65536 < count <= _LIMIT
        or not any(ref["path"] == ["input", key] for key in _BODY.intersection(args))
    ):
        return None
    preview = args[ref["path"][1]]
    if not isinstance(preview, str):
        return None
    try:
        owner = db.execute(
            "SELECT 1 FROM agent_chat_blob_refs WHERE sha=? AND session_id=? AND seq=?",
            (digest, params["sid"], params["call"]),
        ).fetchone()
        if not owner:
            return None
        root = Path(db.execute("PRAGMA database_list").fetchone()[2]).parent
        relative = f"agent_chat_blobs/{digest[:2]}/{digest}.z"
        if check is not None:
            stamp = identity((root / relative).lstat())
            check.stamp = hashlib.sha256(repr((stamp, tuple(row))).encode()).digest()
            if check.unchanged:
                return None
        packed = read_local(root, relative, _LIMIT + 1024)
        if not packed:
            return None
        stream = zlib.decompressobj()
        data = stream.decompress(packed, _LIMIT + 1)
        if not stream.eof or stream.unused_data or len(data) > _LIMIT:
            return None
        if hashlib.sha256(data).hexdigest() != digest:
            return None
        text = data.decode("utf-8")
    except (OSError, sqlite3.Error, UnicodeError, zlib.error):
        return None  # Missing ownership records or corrupt bytes cannot prove a write.
    expected = text[:2048] + f"\n[... {count - 4096} chars not shown ...]\n" + text[-2048:]
    return text if len(text) == count and preview == expected else None


def source(
    db: sqlite3.Connection,
    params: dict,
    matches: Callable[[str], bool],
    check: BodyCheck | None = None,
) -> str | None:
    """Recheck the call, result and paths. The returned text still needs filtering."""
    if params["tool"] not in _WHOLE and params["tool"] != "applypatch":
        return None
    rows = db.execute(_SOURCE, params).fetchmany(2)
    if len(rows) != 1:
        return None
    row = rows[0]
    try:
        name, args, refs = _load(row["invocation"])
        if not isinstance(name, str):
            return None
        local = re.sub(r"^(?:functions\.|fs/|acp/)", "", name.lower())
        if re.sub(r"[-_ ]", "", local) != params["tool"]:
            return None
        record = _source(params["tool"], args)
        if not record:
            return None
        path, text = record
        if not matches(path) or not text:
            return None
        if refs is not None:
            if params["tool"] not in _WHOLE:
                return None
            restored = _stored_body(db, params, args, refs, row, check)
            if restored is None:
                return None
            text = restored
        if len(text.encode("utf-8")) > _LIMIT:
            return None
        reported = _confirmation(_load(row["result"]), row["direct"], text)
        if reported is None or not all(matches(name) for name in reported):
            return None
    except (ValueError, TypeError, RecursionError):
        return None  # Malformed or ambiguous JSON is never a transfer source.
    return text


def suitable(kind: str, text: str, safe: Callable[[str], bool]) -> bool:
    """Filter the whole document. The destination still validates the format."""
    if not _clean(text, safe):
        return False
    if kind == "html":
        decoded = html.unescape(text)
        if not _HTML.fullmatch(text) or (decoded != text and not _clean(decoded, safe)):
            return False
        # A secret can be split over inline elements or encoded as entities.
        visible = re.sub(r"<[^<>]*>", "", decoded)
        return _clean(visible, safe)
    return kind == "obj" and _geometry(text)
