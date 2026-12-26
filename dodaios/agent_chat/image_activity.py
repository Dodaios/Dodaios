"""Link image activity to a specific call, never to the last file mentioned."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from dodaios.agent_chat.events import CLEARED_KIND, make_event

_RASTER = re.compile(r"\.(?:png|jpe?g|webp|gif|avif)$", re.I)
_READ = {
    "viewimage",
    "imageview",
    "openimage",
    "inspectimage",
    "analyzeimage",
    "analyseimage",
    "describeimage",
    "readimage",
    "imageanalysis",
}
_MAKE = {
    "imagegeneration",
    "imagegenerationcall",
    "imagegen",
    "generateimage",
    "generateimages",
    "createimage",
    "editimage",
    "imageedit",
    "texttoimage",
}
_PREFIXES = {"image/png": "iVBORw0KGgo", "image/jpeg": "/9j/", "image/webp": "UklGR"}
CallKey = tuple[str, str, str, str]


def operation(name: str, args: Any = None) -> str:
    """Only explicit image operations, including namespaced tools and file readers."""
    name = re.sub("[^a-z]", "", re.split("__|[:./]", name.lower())[-1])
    if name in _MAKE:
        return "generate"
    if name in _READ or (name in {"read", "readfile", "openfile"} and _paths(args)):
        return "inspect"
    return ""


def _paths(args: Any) -> list[str]:
    if not isinstance(args, dict):
        return []
    if isinstance(args.get("arguments"), dict):
        args = args["arguments"]
    paths = [args.get(key) for key in ("path", "file_path", "filePath", "image_path")]
    for key in ("paths", "image_paths", "referenced_image_paths"):
        if isinstance(args.get(key), list):
            paths.extend(args[key][:20])
    return [p for p in paths if isinstance(p, str) and len(p) <= 4096 and _RASTER.search(p)]


def _path(cwd: str, path: str) -> str:
    # Lexical comparison only. Never stat, resolve or open a tool-supplied path.
    return os.path.normcase(os.path.normpath(os.path.join(cwd, path)))


def acp_images(update: dict[str, Any], name: str) -> list[dict[str, Any]]:
    images = []
    content = update.get("content")
    if isinstance(content, list) and (operation(name) or name.lower() in {"read", "read_file"}):
        for part in content:
            if isinstance(part, dict):
                block = part.get("content", part)
                if isinstance(block, dict) and block.get("type") == "image":
                    images.append(block)
    return images


def native_result(item: dict[str, Any]) -> tuple[str, bool]:
    """Only import inline results. File identifiers and paths need their own delivery channel."""
    status = str(item.get("status") or "done")
    failed = bool(item.get("failure")) or status.lower() in {
        "failed",
        "error",
        "declined",
        "cancelled",
        "canceled",
        "interrupted",
    }
    data = item.get("result")
    if (
        not failed
        and item.get("type") in {"imageGeneration", "image_generation"}
        and isinstance(data, str)
        and data
    ):
        return json.dumps({"type": "image_generation_call", "result": data}), False
    return status, failed


def preview_event(turn_id: str, call_id: str, image: dict[str, Any]) -> dict[str, Any] | None:
    """A real, bounded inline frame. Never persist or follow an address for a draft."""
    mime = str(image.get("mimeType") or "image/png")
    data = image.get("data")
    if (
        mime not in _PREFIXES
        or not isinstance(data, str)
        or len(data) > 4_000_000
        or not data.startswith(_PREFIXES[mime])
        or not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", data)
    ):
        return None
    return make_event(
        "image_preview",
        {
            "turn_id": turn_id,
            "call_id": call_id,
            "frame": f"data:{mime};base64,{data}",
        },
    )


class ImageActivity:
    """Session-local input receipts and outstanding calls shared by every transport."""

    def __init__(self) -> None:
        self.uploads: dict[str, tuple[str, dict[str, str]]] = {}
        self.calls: dict[CallKey, str] = {}

    def remember(
        self, session: str, cwd: str, original: dict[str, Any], stored: dict[str, Any]
    ) -> None:
        from dodaios.agentic_ide.drops import dereference

        if len(self.uploads) >= 128 and session not in self.uploads:
            self.uploads.pop(next(iter(self.uploads)))
        previous, files = self.uploads.setdefault(session, (cwd, {}))
        if previous != cwd:
            files = {}
            self.uploads[session] = (cwd, files)
        inputs = [row for row in original.get("attachments") or [] if isinstance(row, dict)]
        for row, receipt in zip(inputs, stored.get("attachments") or [], strict=False):
            if not isinstance(receipt, dict) or row.get("url") == receipt.get("url"):
                continue
            url = str(receipt.get("url") or "")
            ref = dereference(str(row.get("reference") or ""))
            if ref and row.get("kind") == "image" and url.startswith("/api/outputs/chat-media-"):
                files[_path(cwd, ref)] = url
                if len(files) > 64:
                    files.pop(next(iter(files)))

    def _start(self, session: str, key: CallKey, p: dict[str, Any]) -> None:
        mode = operation(str(p.get("name") or ""), p.get("input"))
        if mode:
            if len(self.calls) >= 1024:
                self.calls.pop(next(iter(self.calls)))
            self.calls[key] = mode
            p["image_mode"] = mode
            if mode == "inspect" and session in self.uploads:
                cwd, files = self.uploads[session]
                urls = [
                    files[_path(cwd, path)]
                    for path in _paths(p.get("input"))
                    if _path(cwd, path) in files
                ]
                if urls:
                    p["image_urls"] = list(dict.fromkeys(urls))

    def apply(self, session: str, event: dict[str, Any]) -> dict[str, Any] | None:
        kind = event.get("kind")
        p = dict(event.get("payload") or {})
        turn, agent, call = (str(p.get(k) or "") for k in ("turn_id", "agent_id", "call_id"))
        key = (session, turn, agent, call)
        if kind in {CLEARED_KIND, "turn_finished"}:
            if kind == CLEARED_KIND:
                self.uploads.pop(session, None)
            for k in list(self.calls):
                if k[0] == session and (kind == CLEARED_KIND or k[1] == turn):
                    del self.calls[k]
            return event
        if kind == "image_preview":
            if key not in self.calls:
                return None
            return make_event(
                "image_preview",
                {
                    "turn_id": turn,
                    "agent_id": agent,
                    "call_id": call,
                    "frame": p.get("frame"),
                },
            )
        if kind not in {"tool_call", "tool_result"}:
            return event
        # The service alone supplies receipt metadata, never a tool argument.
        p.pop("image_urls", None)
        p.pop("image_mode", None)
        if kind == "tool_call" and turn and call:
            self._start(session, key, p)
        elif kind == "tool_result" and (mode := self.calls.pop(key, "")):
            p["image_mode"] = mode
        return {**event, "payload": p}
