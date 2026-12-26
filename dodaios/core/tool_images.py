"""Shared lower-layer helpers to separate tool images from JSON text payloads.

Tools attach screenshots in two shapes:
- ``output["_image"] = {"mime": "image/jpeg", "data": "<base64>"}`` (``computer``,
  ``screen_snapshot``) — including recovery frames on ``success=False``.
- ``ToolResult.artifacts = ({"type": "image", "mime": ..., "data": "<base64>"}, ...)``
  (``read_visible_ui_state``, classic ``screen_snapshot``).

Separating images before JSON serialization keeps text payloads compact (never
truncated or spilled to disk by an MCP client) while letting MCP servers emit
native ``ImageContent`` blocks.
"""

from __future__ import annotations

from typing import Any

#: Per-image byte budget handed back over MCP (mirrors screenshot cap).
MCP_IMAGE_MAX_BYTES = 500_000
#: Upper bound on images emitted for a single tool call.
MCP_MAX_IMAGES = 4


def image_pair(item: Any, *, require_type: bool = False) -> tuple[str, str] | None:
    """Return ``(mime, base64_data)`` when ``item`` is a well-formed image dict."""
    if not isinstance(item, dict):
        return None
    if require_type and item.get("type") != "image":
        return None
    if "type" in item and item.get("type") != "image":
        return None
    data = item.get("data")
    mime = item.get("mime") or item.get("mimeType") or "image/png"
    if not isinstance(data, str) or not data or not isinstance(mime, str):
        return None
    if not mime.startswith("image/"):
        return None
    return mime, data


def strip_output_image(output: Any) -> tuple[Any, tuple[str, str] | None]:
    """Return ``(output_without__image, extracted_pair)`` without mutating ``output``."""
    if not isinstance(output, dict) or "_image" not in output:
        return output, None
    extracted = image_pair(output.get("_image"))
    cleaned = {key: value for key, value in output.items() if key != "_image"}
    return cleaned, extracted


def extract_artifact_images(
    artifacts: Any, *, max_images: int = MCP_MAX_IMAGES
) -> tuple[list[Any], list[tuple[str, str]]]:
    """Split ``artifacts`` into ``(non_image_artifacts, image_pairs)``."""
    if not isinstance(artifacts, (list, tuple)):
        return [], []
    remaining: list[Any] = []
    images: list[tuple[str, str]] = []
    for item in artifacts:
        pair = image_pair(item, require_type=True)
        if pair is None:
            remaining.append(item)
            continue
        if len(images) < max_images:
            images.append(pair)
    return remaining, images


def collect_tool_result_images(
    result: Any, *, max_images: int = MCP_MAX_IMAGES
) -> list[tuple[str, str]]:
    """Collect image pairs from a ``ToolResult`` (``output["_image"]`` and ``artifacts``).

    An ``output["_image"]`` recovery frame (e.g. ``computer`` reporting a foreground
    window change) is returned even when ``success`` is False, because the error
    explicitly instructs the model to inspect that frame. ``artifacts`` are emitted
    only on ``success=True``.
    """
    if result is None:
        return []
    images: list[tuple[str, str]] = []
    _, out_image = strip_output_image(getattr(result, "output", None))
    if out_image is not None and len(images) < max_images:
        images.append(out_image)
    if getattr(result, "success", False):
        _, art_images = extract_artifact_images(
            getattr(result, "artifacts", None),
            max_images=max(0, max_images - len(images)),
        )
        images.extend(art_images)
    return images


def extract_result_images(
    payload: Any, *, max_images: int = MCP_MAX_IMAGES
) -> tuple[Any, list[tuple[str, str]]]:
    """Return ``(payload_without_images, image_pairs)`` for a bridge result dict.

    Handles ``_images`` (from ``RealtimeToolBridge._bounded_result``),
    ``output["_image"]``, top-level ``_image``, and image ``artifacts`` without
    mutating the caller's dict.
    """
    if not isinstance(payload, dict):
        return payload, []
    cleaned = dict(payload)
    images: list[tuple[str, str]] = []

    def _add(pair: tuple[str, str] | None) -> None:
        if pair is not None and len(images) < max_images:
            images.append(pair)

    if "_images" in cleaned:
        raw_images = cleaned.pop("_images")
        if isinstance(raw_images, (list, tuple)):
            for item in raw_images:
                _add(image_pair(item))
    if "_image" in cleaned:
        _add(image_pair(cleaned.pop("_image")))
    if "output" in cleaned:
        out_clean, out_pair = strip_output_image(cleaned["output"])
        cleaned["output"] = out_clean
        _add(out_pair)
    if "artifacts" in cleaned:
        rem, art_pairs = extract_artifact_images(
            cleaned["artifacts"], max_images=max(0, max_images - len(images))
        )
        for pair in art_pairs:
            _add(pair)
        if rem:
            cleaned["artifacts"] = rem
        else:
            cleaned.pop("artifacts", None)
    return cleaned, images


__all__ = [
    "MCP_IMAGE_MAX_BYTES",
    "MCP_MAX_IMAGES",
    "collect_tool_result_images",
    "extract_artifact_images",
    "extract_result_images",
    "image_pair",
    "strip_output_image",
]
