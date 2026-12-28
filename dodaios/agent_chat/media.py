"""Provider-neutral media receipts using the existing Markdown event contract.

Only explicitly returned files inside the chat workspace are archived. Remote
URLs stay remote: this code never fetches an arbitrary tool-supplied address.
Binary tool content is removed from the persisted debug output after archiving.

A coding thread also shows what its agent saved in the computer's temp
folders (:func:`temp_roots`): an agent that only wants to show a chart does
not put it into the person's repository. And an answer can show a
self-contained HTML page: a local ``.html`` file linked with image syntax
(``![title](page.html)``) is archived like a picture, and the chat draws it
in its sandboxed visual frame. A page is never picked up from a mention, a
plain link or a tool result, only from that explicit "show this".
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import os
import re
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from dodaios.missions.standalone_run import write_marker

MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".m4v": "video/mp4",
    ".ogv": "video/ogg",
    ".avi": "video/x-msvideo",
    ".mkv": "video/x-matroska",
    ".mpeg": "video/mpeg",
    ".mpg": "video/mpeg",
    ".wmv": "video/x-ms-wmv",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
}
#: A self-contained page an answer shows (see the module text). Not one of
#: ``MEDIA_TYPES``: those are also found in prose and in tool results.
PAGE_TYPE = "text/html"
PAGE_SUFFIXES = (".html", ".htm")
#: The chat draws a page as a figure; anything larger is no figure
#: (``MAX_PAGE_CHARS`` in ``PagePreview.tsx``).
MAX_PAGE_BYTES = 2_000_000
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_INLINE_BYTES = 24 * 1024 * 1024
MAX_REFERENCES = 128
_EXT = "|".join(re.escape(ext[1:]) for ext in MEDIA_TYPES)
_LINK = re.compile(r"(!?\[[^\]\n]*\]\()(<[^>\n]+>|[^)\n]+)(\))")
_RAW = re.compile(
    rf"(?<![^\s\"'`(=<])(?:https?://|file:///|[A-Za-z]:[/\\]|\./|/)[^\s<>\"'`]+?\.(?:{_EXT})(?:\?[^\s<>\"'`)]+)?(?=$|[\s<>\"'`)])",
    re.I,
)
_BARE = re.compile(rf"(?<![\w:/\\])(?:[\w.-]+[/\\])*[\w.-]+\.(?:{_EXT})(?=$|[\s\"'`),])", re.I)
_QUOTED = re.compile(rf"[\"'`]([^\"'`\r\n]+\.(?:{_EXT}))[\"'`]", re.I)
_MIME_SUFFIX = {mime: ext for ext, mime in reversed(list(MEDIA_TYPES.items()))}
# Tools that only look at things. Their output is what the agent read
# (a README with a CI badge, a file listing, search hits, a screenshot it
# inspected), never something it made for the person.
_INSPECTION_WORDS = {
    "read",
    "view",
    "cat",
    "grep",
    "rg",
    "glob",
    "search",
    "find",
    "fetch",
    "list",
    "ls",
    "tree",
    "browse",
    "navigate",
    "snapshot",
    "lookup",
    "query",
    "screenshot",
}


# Tools that capture what is on a screen or a page (a browser's screenshot, a
# computer-use step, a live preview). The picture such a tool returns is what
# the agent just saw, so a thread shows it; reading a file never counts.
_CAPTURE_WORDS = {
    "screenshot",
    "capture",
    "computer",
    "browser",
    "chrome",
    "preview",
    "snapshot",
    "playwright",
    "puppeteer",
    "screen",
    "desktop",
    "simulator",
    "emulator",
    "navigate",
    "click",
}


def _tool_words(name: str) -> list[str]:
    return re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower())


def is_capture_tool(name: str) -> bool:
    """True for ``mcp__claude-in-chrome__computer`` and ``browser_take_screenshot``."""
    return any(word in _CAPTURE_WORDS for word in _tool_words(name))


def is_inspection_tool(name: str) -> bool:
    """True for ``Read``, ``WebFetch``, ``read_file``, ``mcp__docs__search_pages``."""
    words = _tool_words(name)
    return any(word in _INSPECTION_WORDS or word.rstrip("s") in _INSPECTION_WORDS for word in words)


def is_node_inspection(name: str, args: Any) -> bool:
    """Only 'look' returns internal review frames. Exports remain deliverables."""
    if not isinstance(args, dict) or not re.search(r"(?:^|__|[.:/])(?:node|clip)$", name, re.I):
        return False
    if isinstance(args.get("arguments"), dict):
        args = args["arguments"]
    return str(args.get("operation") or "").strip().lower() == "look"


def node_inspection_log(event: dict[str, Any]) -> dict[str, Any]:
    """Project a node check into the chat log without retaining image bytes."""
    payload = event["payload"]
    output = payload.get("output")
    if isinstance(output, str):
        if not output.lstrip().startswith(("{", "[")):
            return event
        try:
            output = json.loads(output)
        except ValueError:
            # A runner may return plain diagnostic text beginning with a bracket.
            return event
    blocks = output.get("content", output) if isinstance(output, dict) else output
    if not isinstance(blocks, list):
        blocks = [blocks]
    if not any(
        isinstance(block, dict) and block.get("type") in ("image", "image_url", "input_image")
        for block in blocks
    ):
        return event
    text = content_markdown(blocks, {})
    return {**event, "payload": {**payload, "output": text}}


_REF_KEYS = {
    "url",
    "src",
    "uri",
    "path",
    "file",
    "file_path",
    "savedpath",
    "saved_path",
    "image_url",
    "video_url",
    "audio_url",
    "output_file",
    "output_path",
    "image_path",
    "video_path",
}


def media_type(reference: str, hint: str = "") -> str | None:
    if hint in _MIME_SUFFIX:
        return hint
    if reference.startswith("data:"):
        mime = reference[5:].split(";", 1)[0]
        return mime if mime in _MIME_SUFFIX else None
    try:
        normalized = reference.replace("\\", "/")
        path = (
            unquote(urlsplit(normalized).path)
            if normalized.lower().startswith(("http:", "https:", "file:"))
            or normalized.startswith("/api/")
            else normalized
        )
    except ValueError:  # An invalid media URL has no supported type.
        return None
    path = re.sub(r"/(download|raw|view)$", "", path)
    return MEDIA_TYPES.get(Path(path).suffix.lower())


def is_local_page(reference: str) -> bool:
    """True for ``report.html`` and ``file:///tmp/report.html``, never for a web address."""
    ref = reference.strip().removeprefix("<").removesuffix(">")
    drive = re.match(r"^[A-Za-z]:[\\/]", ref)
    if not drive and re.match(r"^(?!file:)[a-z][a-z0-9+.-]*:", ref, re.I):
        return False  # a web address, a data: URL, any other scheme
    if ref.startswith(("/api/", "//", "\\\\")):
        return False
    return ref.split("#", 1)[0].split("?", 1)[0].lower().endswith(PAGE_SUFFIXES)


def temp_roots() -> tuple[Path, ...]:
    """The computer's scratch folders, resolved: where an agent saves what it only shows."""
    roots: list[Path] = []
    for raw in (tempfile.gettempdir(), "/tmp"):  # noqa: S108 - read from, never written to
        try:
            root = Path(raw).resolve(strict=True)
        except OSError:  # no such folder on this system (``/tmp`` on Windows)
            continue
        if root.is_dir() and root not in roots:
            roots.append(root)
    return tuple(roots)


def display_url(url: str, mime: str) -> str:
    if media_type(url):
        return url
    return url + ("&" if "#" in url else "#") + "jarvis-media=" + quote(mime, safe="")


def media_markdown(url: str, mime: str) -> str:
    kind = mime.split("/", 1)[0]
    return ("!" if kind == "image" else "") + f"[{kind}](<{display_url(url, mime)}>)"


def content_markdown(blocks: list[Any], receipts: dict[str, str]) -> str:
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
            continue
        urls: list[str] = []

        def visit(value: Any, urls: list[str] = urls) -> None:
            if isinstance(value, str) and value in receipts and value not in urls:
                urls.append(value)
            elif isinstance(value, dict):
                for child in value.values():
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)

        visit(block)
        parts.extend(media_markdown(url, receipts[url]) for url in urls)
    return "\n\n".join(part for part in parts if part)


def _rewrite_media_value(value: Any, kind: str, normalizer: MediaNormalizer) -> str:
    if isinstance(value, str):
        try:
            parsed = json.loads(value) if value.lstrip().startswith(("{", "[")) else None
        except ValueError:  # Malformed JSON falls through to text normalization.
            parsed = None
        processed = normalizer.structured(parsed, scan_text=True) if parsed is not None else None
        if parsed is not None:
            rewritten = json.dumps(processed, ensure_ascii=False)
        elif kind == "tool_result":
            rewritten = normalizer.structured(value, scan_text=True)
        else:
            rewritten = normalizer.text(value)
        content = processed.get("content") if isinstance(processed, dict) else processed
        if (
            kind == "assistant_text"
            and isinstance(content, list)
            and all(isinstance(block, dict) and "type" in block for block in content)
            and (normalizer.receipts or normalizer.errors)
        ):
            rewritten = content_markdown(content, normalizer.receipts)
    else:
        rewritten = json.dumps(normalizer.structured(value, scan_text=True), ensure_ascii=False)
    return str(rewritten)


class MediaNormalizer:
    def __init__(
        self,
        cwd: Path,
        outputs_root: Path,
        scope: str,
        *,
        prose: bool = True,
        prose_images: bool = True,
        binary_only: bool = False,
        extra_roots: Sequence[Path] = (),
    ) -> None:
        # ``prose`` scans free text for mentioned files. Only the agent's own
        # words get that; tool output is full of paths and URLs it merely saw.
        self.prose = prose
        # ``prose_images`` allows free-text scans to pick up image mentions
        # without explicit ``![alt](path)`` syntax. Coding threads turn this
        # off so naming project assets (icons, logos, SVGs) never floods the
        # transcript with auto-appended pictures.
        self.prose_images = prose_images
        # ``binary_only`` keeps only pictures the tool returned inline (a
        # capture tool's screenshot), never a path or URL it mentions.
        self.binary_only = binary_only
        self.cwd = cwd.expanduser().resolve()
        # Folders beside the workspace an explicit reference may name. Files
        # merely mentioned in prose are still looked for in the workspace only.
        self.roots = (self.cwd, *(root.resolve() for root in extra_roots))
        self.outputs_root = outputs_root.resolve()
        self.scope = scope
        self.receipts: dict[str, str] = {}
        self.archived: set[str] = set()
        self.errors: list[str] = []
        self._resolved: dict[str, str] = {}

    def _remember(self, url: str, mime: str) -> str:
        if len(self.receipts) >= MAX_REFERENCES and url not in self.receipts:
            raise ValueError("Too many media files in one tool result")
        self.receipts[url] = mime
        return url

    def _archive(self, handle: Any, suffix: str, expected: os.stat_result | None = None) -> str:
        self.outputs_root.mkdir(parents=True, exist_ok=True)
        # Staging is outside the deliverable subtree, so the gallery cannot
        # expose a half-written video while it is being copied.
        with tempfile.TemporaryDirectory(prefix=".chat-media-", dir=self.outputs_root) as temp:
            staged = Path(temp) / ("media" + suffix)
            digest = hashlib.sha256(self.scope.encode())
            total = 0
            with staged.open("wb") as target:
                while chunk := handle.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_FILE_BYTES:
                        raise ValueError("Media file exceeds the 512 MiB import limit")
                    digest.update(chunk)
                    target.write(chunk)
            if total == 0:
                raise ValueError("Media file is empty")
            if expected is not None:
                actual = os.fstat(handle.fileno())
                if (expected.st_size, expected.st_mtime_ns, expected.st_ino) != (
                    actual.st_size,
                    actual.st_mtime_ns,
                    actual.st_ino,
                ):
                    raise ValueError("Media file changed while being imported")
            key = digest.hexdigest()[:24]
            run = self.outputs_root / f"chat-media-{key}"
            files = run / "tasks" / "chat" / "artifacts" / "files"
            if run.resolve() != run or not files.resolve().is_relative_to(run):
                raise ValueError("Media archive path leaves its own directory")
            files.mkdir(parents=True, exist_ok=True)
            name = "media" + suffix
            os.replace(staged, files / name)
            write_marker(run, kind="chat_media", title="Chat media")
        url = (
            f"/api/outputs/{run.name}/files/tasks/chat/artifacts/files/{name}"
            "/download?disposition=inline"
        )
        self.archived.add(url)
        return url

    def preview_images(self, text: str) -> str:
        """Import only explicit, content-addressed review PNGs for this checkout."""
        from dodaios.core.preview_screens import preview_cache_root, read

        root = preview_cache_root(self.cwd) / "screens"

        def replace(match: re.Match[str]) -> str:
            if not match[1].startswith("!"):
                return match[0]
            file = Path(match[2].removeprefix("<").removesuffix(">"))
            if file.parent.parent != root or file.suffix != ".png":
                return match[0]
            try:
                if file.resolve(strict=True) != file:
                    return match[0]
                data = read(root.parent, file.parent.name, file.stem)
                url = self._archive(io.BytesIO(data), ".png")
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                # Leave the reference intact for the ordinary delivery error.
                self.errors.append(str(exc))
                return match[0]
            return f"{match[1]}<{url}>)"

        parts = re.split(r"(```[\s\S]*?```)", text)
        for i in range(0, len(parts), 2):
            parts[i] = _LINK.sub(replace, parts[i])
        return "".join(parts)

    def _inside(self, file: Path) -> bool:
        return any(file.is_relative_to(root) for root in self.roots)

    def reference(self, raw: str, hint: str = "", *, page: bool = False) -> str:
        """``raw`` as an address the chat can load, or ``raw`` itself.

        ``page`` is set for the target of image syntax only: there a local
        HTML file is something the answer shows.
        """
        ref = raw.strip().removeprefix("<").removesuffix(">")
        if ref in self._resolved:
            return self._resolved[ref]
        mime = media_type(ref, hint)
        if not mime and page and is_local_page(ref):
            mime = PAGE_TYPE
        if not mime:
            return raw
        try:
            if ref.startswith("data:"):
                header, encoded = ref.split(",", 1)
                if header != f"data:{mime};base64" or len(encoded) > (
                    MAX_INLINE_BYTES * 4 // 3 + 4
                ):
                    raise ValueError("Unsupported or oversized inline media")
                data = base64.b64decode(encoded, validate=True)
                if len(data) > MAX_INLINE_BYTES:
                    raise ValueError("Inline media exceeds the import limit")
                url = self._archive(io.BytesIO(data), _MIME_SUFFIX[mime])
            elif ref.lower().startswith(("https://", "http://")):
                parsed = urlsplit(ref)
                if (
                    not parsed.hostname
                    or parsed.username
                    or parsed.password
                    or re.search(r"[\x00-\x20<>]", ref)
                ):
                    raise ValueError("Invalid media URL")
                url = ref
            elif ref.startswith("/api/"):
                url = ref
            else:
                if ref.startswith("file:"):
                    parsed = urlsplit(ref)
                    if parsed.netloc:
                        raise ValueError("Network file locations are not chat artifacts")
                    ref = unquote(parsed.path)
                    if re.match(r"^/[A-Za-z]:/", ref):
                        ref = ref[1:]
                if ref.startswith(("\\\\", "//")):
                    raise ValueError("Network file locations are not chat artifacts")
                if mime == PAGE_TYPE:
                    ref = ref.split("#", 1)[0].split("?", 1)[0]
                file = Path(ref).expanduser()
                file = (file if file.is_absolute() else self.cwd / file).resolve()
                if not self._inside(file):
                    raise ValueError("Media file is outside this chat workspace")
                if "%" in ref and not file.exists():
                    decoded = Path(unquote(ref)).expanduser()
                    file = (decoded if decoded.is_absolute() else self.cwd / decoded).resolve()
                    if not self._inside(file):
                        raise ValueError("Media file is outside this chat workspace")
                before = file.stat()
                if mime == PAGE_TYPE and before.st_size > MAX_PAGE_BYTES:
                    raise ValueError("Page is too large to show in the chat")
                with file.open("rb") as source:
                    url = self._archive(source, file.suffix.lower(), before)
            self._resolved[raw] = self._remember(url, mime)
            return url
        except (OSError, ValueError, binascii.Error) as exc:
            # The original receipt remains inspectable, alongside a visible
            # delivery error. Never replace missing pixels with a success claim.
            self.errors.append(str(exc))
            return raw

    def text(self, text: str) -> str:
        stripped = text.strip()
        if stripped.startswith("<") and stripped.endswith(">") and media_type(stripped[1:-1]):
            return self.reference(stripped[1:-1])
        if text.strip().startswith("data:") and media_type(text.strip()):
            return self.reference(text.strip())
        # Code examples are not output receipts. Do not expose a file merely
        # because an instruction block happens to mention its name.
        parts = re.split(r"(```[\s\S]*?```)", text)
        for i in range(0, len(parts), 2):
            part = parts[i]

            def link(match: re.Match[str]) -> str:
                raw = match[2].strip()
                unwrapped = raw.removeprefix("<").removesuffix(">").strip()
                is_image = match[1].startswith("!")
                if not is_image:
                    # Plain Markdown links to images (e.g. ``[logo.png](file:///...)``)
                    # are inline file references, never embedded pictures. Keep
                    # them intact so the UI renders them as inline file chips
                    # instead of breaking sentences into block image cards.
                    mime = media_type(unwrapped)
                    if mime and mime.startswith("image/"):
                        return match[0]
                # Image syntax says "show this": there a local page counts too.
                url = self.reference(raw, page=is_image)
                return match[0] if url == raw else match[1] + "<" + url + ">" + match[3]

            def scan_ref(ref: str) -> None:
                if not self.prose_images:
                    mime = media_type(ref)
                    if mime and mime.startswith("image/"):
                        return
                self.reference(ref)

            part = _LINK.sub(link, part)
            # Scan other explicit URL/path receipts, without changing prose.
            without_links = _LINK.sub("", part)
            for match in _QUOTED.finditer(without_links):
                ref = match[1]
                candidate = (self.cwd / ref).resolve()
                if ref.startswith(("http://", "https://", "file:///")) or (
                    candidate.is_relative_to(self.cwd) and candidate.is_file()
                ):
                    scan_ref(ref)
            for match in _RAW.finditer(without_links):
                ref = match[0]
                if ref.startswith(("http://", "https://")):
                    scan_ref(ref)
                    continue
                path_ref = ref
                if path_ref.startswith("file:"):
                    path_ref = unquote(urlsplit(path_ref).path)
                    if re.match(r"^/[A-Za-z]:/", path_ref):
                        path_ref = path_ref[1:]
                candidate = (self.cwd / path_ref).resolve()
                if candidate.is_relative_to(self.cwd) and candidate.is_file():
                    scan_ref(ref)
            for match in _BARE.finditer(without_links):
                candidate = (self.cwd / match[0]).resolve()
                if candidate.is_relative_to(self.cwd) and candidate.is_file():
                    scan_ref(match[0])
            parts[i] = part
        return "".join(parts)

    def structured(
        self, value: Any, depth: int = 0, inherited_hint: str = "", scan_text: bool = False
    ) -> Any:
        if depth > 12:
            return value
        if isinstance(value, list):
            return [self.structured(item, depth + 1, inherited_hint, scan_text) for item in value]
        if isinstance(value, dict):
            result = dict(value)
            hint = str(
                value.get("mimeType")
                or value.get("mime_type")
                or value.get("media_type")
                or value.get("content_type")
                or inherited_hint
            )
            if not hint:
                hint = {
                    "image": "image/png",
                    "image_url": "image/png",
                    "input_image": "image/png",
                    "image_generation_call": "image/png",
                    "video": "video/mp4",
                    "video_url": "video/mp4",
                    "audio": "audio/mpeg",
                }.get(str(value.get("type")), "")
            hint = hint.split(";", 1)[0].strip().lower()
            binary_keys = ["data", "blob"]
            if value.get("type") == "image_generation_call":
                binary_keys.append("result")
            for binary_key in binary_keys:
                if hint in _MIME_SUFFIX and isinstance(value.get(binary_key), str):
                    uri = self.reference(f"data:{hint};base64,{value[binary_key]}", hint)
                    result.pop(binary_key, None)
                    if not uri.startswith("data:"):
                        result["url"] = uri
                    else:
                        result["media_error"] = "Media import failed"
            if isinstance(value.get("b64_json"), str):
                uri = self.reference("data:image/png;base64," + value["b64_json"], "image/png")
                if not uri.startswith("data:"):
                    result.pop("b64_json", None)
                    result["url"] = uri
            # A row carrying an ``image_ref`` names a picture the person
            # supplied (an upload, an app shot). Its path is the copy handed
            # to an agent with a work order: the person's input, not a result.
            handed_over = isinstance(value.get("image_ref"), str)
            for key, child in list(result.items()):
                if (self.binary_only or handed_over) and (
                    key in {"image_url", "video_url", "audio_url"} or key.lower() in _REF_KEYS
                ):
                    continue
                if (
                    key in {"image_url", "video_url", "audio_url"}
                    and isinstance(child, dict)
                    and isinstance(child.get("url"), str)
                ):
                    mime = {
                        "image_url": "image/png",
                        "video_url": "video/mp4",
                        "audio_url": "audio/mpeg",
                    }[key]
                    result[key] = {**child, "url": self.reference(child["url"], mime)}
                elif key.lower() in _REF_KEYS and isinstance(child, str):
                    key_hint = {
                        "image_url": "image/png",
                        "video_url": "video/mp4",
                        "audio_url": "audio/mpeg",
                    }.get(key, hint)
                    result[key] = self.reference(child, key_hint)
                elif key not in {"b64_json"}:
                    child_hint = {
                        "images": "image/png",
                        "image": "image/png",
                        "videos": "video/mp4",
                        "video": "video/mp4",
                        "audio": "audio/mpeg",
                    }.get(key, hint if key in {"source", "resource", "result"} else "")
                    if key != "data" or not isinstance(child, str):
                        result[key] = self.structured(
                            child,
                            depth + 1,
                            child_hint,
                            key
                            in {
                                "text",
                                "output",
                                "outputs",
                                "content",
                                "result",
                                "data",
                                "artifacts",
                                "files",
                                "media",
                            },
                        )
            return result
        if isinstance(value, str):
            if self.binary_only:
                return value
            if inherited_hint:
                return self.reference(value, inherited_hint)
            if scan_text and not self.prose:
                # A value that is only a file or URL is an explicit result;
                # one mentioned inside text is not.
                ref = value.strip()
                return self.reference(ref) if ref and not re.search(r"\s", ref) else value
            return self.text(value) if scan_text else value
        return value


def has_preview_image(event: dict[str, Any]) -> bool:
    payload = event.get("payload")
    if event.get("kind") != "assistant_text" or not isinstance(payload, dict):
        return False
    text = payload.get("text")
    return isinstance(text, str) and ".cache" in text and "screens" in text and "![" in text


def restore_preview_images(session: Any, events: list[dict[str, Any]]) -> None:
    """Repair old local review links in the outgoing snapshot only."""
    for event in events:
        if not has_preview_image(event):
            continue
        payload = event["payload"]
        text = payload["text"]
        from dodaios.core.paths import repo_root, resolve_outputs_root

        media = MediaNormalizer(
            Path(session.cwd), resolve_outputs_root(repo_root()), session.session_id
        )
        payload["text"] = media.preview_images(text)


def _effective_media_kind(event: dict[str, Any]) -> str | None:
    """Return the normalized media event kind, or ``None``."""
    kind = event.get("kind")
    payload = event.get("payload") or {}
    if payload.get("is_error"):
        return None
    if kind == "notice" and payload.get("kind") == "call_message":
        return "assistant_text"
    if kind == "notice" and payload.get("kind") == "message_queued" and payload.get("attachments"):
        return "message_queued"
    return str(kind) if kind in {"assistant_text", "tool_result", "user_message"} else None


def normalize_media_event(
    event: dict[str, Any],
    *,
    cwd: Path,
    outputs_root: Path,
    scope: str,
    tool_name: str = "",
    extra_roots: Sequence[Path] = (),
    prose_images: bool = True,
    preview_images: bool = False,
) -> list[dict[str, Any]]:
    kind = _effective_media_kind(event)
    payload = event.get("payload") or {}
    if kind is None:
        return [event]
    tool_name = tool_name or str(payload.get("name") or "")
    # Ordinary reads stay private. Explicit image activity and screen captures
    # can show bytes the tool returned, never a path that appeared in its text.
    looked = kind == "tool_result" and is_inspection_tool(tool_name)
    activity = payload.get("image_mode") if kind == "tool_result" else None
    inspecting = activity == "inspect"
    capture = inspecting or (looked and is_capture_tool(tool_name))
    if looked and not capture:
        return [event]
    normalizer = MediaNormalizer(
        cwd,
        outputs_root,
        scope,
        prose=kind != "tool_result",
        prose_images=prose_images,
        binary_only=capture,
        extra_roots=extra_roots,
    )
    if kind in {"user_message", "message_queued"}:
        from dodaios.agentic_ide.drops import dereference

        attachments = []
        for row in payload.get("attachments") or []:
            if not isinstance(row, dict):
                continue
            receipt = {key: value for key, value in row.items() if key != "reference"}
            ref = dereference(str(row.get("reference") or ""))
            if ref and media_type(ref):
                url = normalizer.reference(ref)
                if url != ref:
                    receipt["url"] = url
            attachments.append(receipt)
        result = (
            [{**event, "payload": {**payload, "attachments": attachments}}]
            if "attachments" in payload
            else [event]
        )
        if kind == "user_message" and normalizer.errors:
            result.append(
                {
                    **event,
                    "kind": "error",
                    "payload": {
                        # The turn itself succeeded; only a picture is missing.
                        "display_only": True,
                        "message": "Attached media could not be displayed: "
                        + "; ".join(dict.fromkeys(normalizer.errors)),
                    },
                }
            )
        return result
    field = "text" if kind == "assistant_text" else "output"
    value = payload.get(field, "")
    if preview_images and kind == "assistant_text" and isinstance(value, str) and ".cache" in value:
        value = normalizer.preview_images(value)
    rewritten = _rewrite_media_value(value, kind, normalizer)
    result = [{**event, "payload": {**payload, field: rewritten}}]
    if activity:
        # Only bytes archived by THIS event. A URL in tool text is not proof
        # of access. Inspection stays in the activity, never in the answer.
        images = [url for url, mime in normalizer.receipts.items()
                  if url in normalizer.archived and mime.startswith("image/")]
        if images:
            result[0]["payload"]["image_urls"] = images
        if inspecting:
            normalizer.receipts.clear()
    # Explicit Markdown in assistant prose is already rendered in place.
    inline = (
        set(re.findall(r"\]\(<?([^)>]+)>?\)", rewritten)) if kind == "assistant_text" else set()
    )
    if kind == "assistant_text":
        prose = re.sub(r"`[^`]*`", "", rewritten)
        inline.update(
            match[0]
            for match in _RAW.finditer(prose)
            if match[0].startswith(("http://", "https://"))
        )
    for url, mime in normalizer.receipts.items():
        if url in inline or display_url(url, mime) in inline:
            continue
        key = hashlib.sha256((str(payload.get("turn_id")) + url).encode()).hexdigest()[:24]
        markdown = media_markdown(url, mime)
        result.append(
            {
                **event,
                "kind": "assistant_text",
                "payload": {
                    "turn_id": payload.get("turn_id"),
                    "message_id": f"media-{key}",
                    "text": markdown,
                    "media_only": True,
                },
            }
        )
    if normalizer.errors:
        result.append(
            {
                **event,
                "kind": "error",
                "payload": {
                    "turn_id": payload.get("turn_id"),
                    # The turn itself succeeded; only a picture is missing.
                    "display_only": True,
                    "message": "Media could not be displayed: "
                    + "; ".join(dict.fromkeys(normalizer.errors)),
                },
            }
        )
    return result
