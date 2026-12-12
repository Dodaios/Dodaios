"""Shared protobuf decoder for Antigravity (``agy``) ``gen_metadata`` blobs.

Measured across Antigravity 1.1.20 through Gemini 4 and Vertex Claude builds:
* ``1.4`` holds the single model-call usage block (repeated verbatim at
  ``1.17.2``): field 2 = uncached input, field 3 = total output (= field 9
  response + field 10 thinking), field 5 = cache read, field 7 = response id.
* ``1.9.10`` holds exact context window telemetry: field 1 = tokens in context,
  field 4 = context window size (e.g. 512 000, 840 000, 256 000).
* ``1.19`` (or top-level field 19 in legacy fixtures) names the model id.
"""

from __future__ import annotations

import re

_AGY_MODEL_RE = re.compile(
    r"^(gemini-[\w.-]+|claude-[\w.-]+|gpt-oss-[\w.-]+)$", re.IGNORECASE
)
_AGY_EFFORT_SUFFIXES = ("-low", "-medium", "-high", "-xhigh", "-max")


def _agy_model_id(raw: str) -> str:
    """Strip the effort suffix agy appends to Gemini ids (``-medium``)."""
    model = raw.strip()
    for suffix in _AGY_EFFORT_SUFFIXES:
        if model.lower().endswith(suffix):
            return model[: -len(suffix)]
    return model


def _pb_varint(buf: bytes, i: int) -> tuple[int, int] | None:
    n = 0
    shift = 0
    while i < len(buf):
        byte = buf[i]
        i += 1
        n |= (byte & 0x7F) << shift
        if byte < 0x80:
            return n, i
        shift += 7
        if shift > 70:
            return None
    return None


def _pb_fields(buf: bytes) -> list[tuple[int, int, bytes | int]]:
    """``(field, wire_type, value)`` for one protobuf message. Never raises."""
    out: list[tuple[int, int, bytes | int]] = []
    i = 0
    n = len(buf)
    while i < n:
        parsed = _pb_varint(buf, i)
        if parsed is None:
            break
        key, i = parsed
        field_no, wtype = key >> 3, key & 7
        if wtype == 0:
            parsed = _pb_varint(buf, i)
            if parsed is None:
                break
            val, i = parsed
            out.append((field_no, wtype, val))
        elif wtype == 1:
            if i + 8 > n:
                break
            out.append((field_no, wtype, int.from_bytes(buf[i : i + 8], "little")))
            i += 8
        elif wtype == 2:
            parsed = _pb_varint(buf, i)
            if parsed is None:
                break
            length, i = parsed
            if i + length > n:
                break
            out.append((field_no, wtype, buf[i : i + length]))
            i += length
        elif wtype == 5:
            if i + 4 > n:
                break
            out.append((field_no, wtype, int.from_bytes(buf[i : i + 4], "little")))
            i += 4
        else:
            break
    return out


def _agy_decode_str(value: bytes | int) -> str:
    if not isinstance(value, bytes | bytearray):
        return ""
    try:
        text = bytes(value).decode("utf-8")
    except UnicodeDecodeError:  # binary protobuf payload, not UTF-8 text
        return ""
    return text if text.isprintable() or "\n" in text else ""


def _agy_usage_from_fields(
    fields: list[tuple[int, int, bytes | int]],
    *,
    require_bot: bool = True,
) -> tuple[int, int, int] | None:
    by_field: dict[int, list[bytes | int]] = {}
    for field_no, _wtype, value in fields:
        by_field.setdefault(field_no, []).append(value)
    if require_bot:
        bot = next((_agy_decode_str(v) for v in by_field.get(7, [])), "")
        if not bot.startswith("bot-"):
            return None
    tokens_in = next((int(v) for v in by_field.get(2, []) if isinstance(v, int)), 0)
    tokens_out = next((int(v) for v in by_field.get(3, []) if isinstance(v, int)), 0)
    tokens_cached = next((int(v) for v in by_field.get(5, []) if isinstance(v, int)), 0)
    if tokens_in + tokens_out + tokens_cached <= 0:
        return None
    return tokens_in, tokens_out, tokens_cached


def _agy_collect_usage(
    buf: bytes, found: list[tuple[int, int, int]], depth: int = 0
) -> None:
    if depth > 8 or not buf:
        return
    fields = _pb_fields(buf)
    if depth == 0:
        inner = next(
            (
                bytes(v)
                for f, wt, v in fields
                if f == 1 and wt == 2 and isinstance(v, bytes | bytearray)
            ),
            None,
        )
        if inner is not None:
            for f, wt, v in _pb_fields(inner):
                if f == 4 and wt == 2 and isinstance(v, bytes | bytearray):
                    usage = _agy_usage_from_fields(_pb_fields(bytes(v)), require_bot=False)
                    if usage is not None:
                        found.append(usage)
                        return
    usage = _agy_usage_from_fields(fields)
    if usage is not None:
        found.append(usage)
        return
    for _field, wtype, value in fields:
        if wtype == 2 and isinstance(value, bytes | bytearray):
            _agy_collect_usage(bytes(value), found, depth + 1)


def _agy_model_from_blob(buf: bytes, depth: int = 0) -> str:
    if depth > 6 or not buf:
        return ""
    for _field, wtype, value in _pb_fields(buf):
        if wtype != 2:
            continue
        text = _agy_decode_str(value if isinstance(value, bytes | bytearray) else b"")
        if text and _AGY_MODEL_RE.match(text):
            return _agy_model_id(text)
    for _field, wtype, value in _pb_fields(buf):
        if wtype == 2 and isinstance(value, bytes | bytearray):
            nested = _agy_model_from_blob(bytes(value), depth + 1)
            if nested:
                return nested
    return ""


def _agy_usage_dict(buf: bytes) -> dict[str, int] | None:
    by_field: dict[int, list[bytes | int]] = {}
    for field_no, _wtype, value in _pb_fields(buf):
        by_field.setdefault(field_no, []).append(value)
    tokens_in = next((int(v) for v in by_field.get(2, ()) if isinstance(v, int)), 0)
    tokens_out = next((int(v) for v in by_field.get(3, ()) if isinstance(v, int)), 0)
    tokens_cached = next((int(v) for v in by_field.get(5, ()) if isinstance(v, int)), 0)
    thinking = next((int(v) for v in by_field.get(10, ()) if isinstance(v, int)), 0)
    if tokens_in + tokens_out + tokens_cached <= 0:
        return None
    usage: dict[str, int] = {"input_tokens": tokens_in, "output_tokens": tokens_out}
    if tokens_cached > 0:
        usage["cache_read_input_tokens"] = tokens_cached
    if thinking > 0:
        usage["thinking_tokens"] = thinking
    return usage


def _agy_context_block(buf: bytes) -> tuple[int, int | None] | None:
    for field_no, wtype, value in _pb_fields(buf):
        if field_no != 10 or wtype != 2 or not isinstance(value, bytes | bytearray):
            continue
        inner = {
            f: int(v) for f, w, v in _pb_fields(bytes(value)) if w == 0 and isinstance(v, int)
        }
        used = inner.get(1, 0)
        window = inner.get(4, 0)
        if used > 0:
            return used, (window if window > 0 else None)
    return None


def _scan_gen_metadata_fields(
    inner_bytes: bytes,
) -> tuple[dict[str, int] | None, tuple[int, int | None] | None, str]:
    usage: dict[str, int] | None = None
    ctx: tuple[int, int | None] | None = None
    model = ""
    for field_no, wtype, value in _pb_fields(inner_bytes):
        if wtype != 2 or not isinstance(value, bytes | bytearray):
            continue
        raw = bytes(value)
        if field_no == 4 and usage is None:
            usage = _agy_usage_dict(raw)
        elif field_no == 9 and ctx is None:
            ctx = _agy_context_block(raw)
        elif not model:
            text = _agy_decode_str(raw)
            if text and (field_no == 19 or _AGY_MODEL_RE.match(text)):
                model = _agy_model_id(text)
    return usage, ctx, model


def parse_agy_gen_metadata(
    blob: bytes,
) -> tuple[dict[str, int] | None, tuple[int, int | None] | None, str]:
    """Extract ``(usage, (ctx_used, ctx_window), model)`` from one ``gen_metadata.data`` blob."""
    if not blob:
        return None, None, ""
    top = _pb_fields(blob)
    inner_bytes = next(
        (bytes(v) for f, w, v in top if f == 1 and w == 2 and isinstance(v, bytes | bytearray)),
        None,
    )
    if inner_bytes is None:
        return None, None, ""
    usage, ctx, model = _scan_gen_metadata_fields(inner_bytes)
    if ctx is None and usage is not None:
        used = (
            usage.get("input_tokens", 0)
            + usage.get("cache_read_input_tokens", 0)
            + usage.get("output_tokens", 0)
        )
        if used > 0:
            ctx = (used, None)
    if not model:
        model = _agy_model_from_blob(blob)
    return usage, ctx, model
