"""Linear-time removal of inline model reasoning tags from read-aloud text.

Some coding-agent runners or local models emit inline reasoning blocks such as
``<think>...</think>`` or ``<thinking>...</thinking>`` inside answer text (or
start mid-thought after a prompt-prefilled opener and emit only a closing
``</think>``). This scanner removes those reasoning spans in linear time without
HTML-tag regexes, while keeping fenced code blocks and inline backtick code
spans intact so prose that talks about ``<think>`` is never truncated.
"""

from __future__ import annotations

from typing import Final

REASONING_TAGS: Final[tuple[str, ...]] = (
    "think",
    "thinking",
    "thought",
    "reasoning",
    "antthinking",
)


def _match_reasoning_tag(lower: str, pos: int) -> tuple[str, bool, int] | None:
    """Return ``(tag, is_close, end)`` when ``lower[pos]`` starts a reasoning tag."""
    n = len(lower)
    if pos >= n or lower[pos] != "<":
        return None
    i = pos + 1
    is_close = i < n and lower[i] == "/"
    if is_close:
        i += 1
    for tag in REASONING_TAGS:
        if not lower.startswith(tag, i):
            continue
        after = i + len(tag)
        if after >= n:
            continue
        if is_close:
            while after < n and lower[after] in " \t\r\n":
                after += 1
            if after < n and lower[after] == ">":
                return tag, True, after + 1
        elif lower[after] in "> \t\r\n/":
            close_gt = lower.find(">", after)
            if close_gt != -1:
                return tag, False, close_gt + 1
    return None


def _fence_opener(text: str, pos: int) -> tuple[str, int] | None:
    """Return ``(marker, line_end)`` when a Markdown code fence opens at ``pos``."""
    n = len(text)
    i = pos
    spaces = 0
    while i < n and text[i] == " " and spaces < 3:
        i += 1
        spaces += 1
    if i >= n or text[i] not in ("`", "~"):
        return None
    ch = text[i]
    j = i
    while j < n and text[j] == ch:
        j += 1
    if j - i < 3:
        return None
    line_end = text.find("\n", j)
    end = n if line_end == -1 else line_end + 1
    if ch == "`" and "`" in text[j:end]:
        return None
    return text[i:j], end


def _is_fence_close(line: str, fence: str) -> bool:
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3:
        return False
    return stripped.startswith(fence) and not stripped.strip().strip(fence[0])


def _skip_inline_code(text: str, pos: int) -> int:
    """Return the index after a backtick code span starting at ``pos``."""
    n = len(text)
    j = pos
    while j < n and text[j] == "`":
        j += 1
    delim = text[pos:j]
    close = text.find(delim, j)
    return close + len(delim) if close != -1 else j


def strip_reasoning_markup(text: str) -> str:
    """Remove inline reasoning blocks from *text*, preserving code spans and fences."""
    if "<" not in text:
        return text.strip()
    lower = text.lower()
    n = len(text)
    out: list[str] = []
    i = 0
    in_tag: str | None = None
    fence: str | None = None
    saw_closed = False
    at_line_start = True

    while i < n:
        if in_tag is not None:
            hit = lower.find(f"</{in_tag}", i)
            if hit == -1:
                break
            matched = _match_reasoning_tag(lower, hit)
            if matched is not None and matched[0] == in_tag and matched[1]:
                i = matched[2]
                in_tag = None
                saw_closed = True
                at_line_start = i == 0 or text[i - 1] == "\n"
            else:
                i = hit + 1
            continue

        if fence is not None:
            line_end = text.find("\n", i)
            end = n if line_end == -1 else line_end + 1
            line = text[i:end]
            out.append(line)
            if _is_fence_close(line, fence):
                fence = None
            i = end
            at_line_start = True
            continue

        if at_line_start:
            opened = _fence_opener(text, i)
            if opened is not None:
                fence, end = opened
                out.append(text[i:end])
                i = end
                at_line_start = True
                continue

        ch = text[i]
        if ch == "`":
            end = _skip_inline_code(text, i)
            out.append(text[i:end])
            at_line_start = text[end - 1] == "\n"
            i = end
            continue

        if ch == "<":
            matched = _match_reasoning_tag(lower, i)
            if matched is not None:
                tag, is_close, end = matched
                if not is_close:
                    in_tag = tag
                elif not saw_closed:
                    # A stray closer with no opener means the model started
                    # mid-thought (prompt-prefilled <think>): drop the prefix.
                    out.clear()
                    saw_closed = True
                i = end
                at_line_start = i == 0 or text[i - 1] == "\n"
                continue

        out.append(ch)
        at_line_start = ch == "\n"
        i += 1

    return "".join(out).strip()
