"""Linear-time terminal escape sequence sanitizers.

Provides forward-only $O(n)$ scanners that replace backtracking regular
expressions when stripping terminal control sequences from untrusted PTY output.
"""

from __future__ import annotations

_ESC = "\x1b"
_BEL = "\x07"
_OSC_INTRO = "\x1b]"
_OSC_ST = "\x1b\\"


def strip_osc_sequences(text: str) -> str:
    """Remove complete OSC (``ESC ] ... BEL`` / ``ESC ] ... ESC \\``) sequences in $O(n)$ time.

    Uses a single forward-only scan with cached terminator positions and no
    regular-expression backtracking so adversarial or unterminated OSC payloads
    (e.g. tens of thousands of unterminated ``ESC ]`` frames) finish in strictly
    linear time.
    """
    if not text or _OSC_INTRO not in text:
        return text
    # Fast C-level check: without any BEL or ST terminator no OSC can complete.
    if _BEL not in text and _OSC_ST not in text:
        return text

    out: list[str] = []
    n = len(text)
    find = text.find
    i = 0
    emit_from = 0
    next_bel = -2
    next_st = -2

    while i < n:
        esc = find(_OSC_INTRO, i)
        if esc == -1:
            break

        body_start = esc + 2
        if next_bel != -1 and next_bel < body_start:
            next_bel = find(_BEL, body_start)
        if next_st != -1 and next_st < body_start:
            next_st = find(_OSC_ST, body_start)

        if next_bel == -1 and next_st == -1:
            break

        next_esc = find(_ESC, body_start)

        if next_bel != -1 and (next_esc == -1 or next_bel < next_esc):
            if esc > emit_from:
                out.append(text[emit_from:esc])
            i = next_bel + 1
            emit_from = i
            continue

        if next_esc == next_st and next_st != -1:
            if esc > emit_from:
                out.append(text[emit_from:esc])
            i = next_st + 2
            emit_from = i
            continue

        # Interrupted by another ESC (not ST): advance strictly forward without
        # slicing or emitting yet.
        i = next_esc

    if emit_from == 0:
        return text
    if emit_from < n:
        out.append(text[emit_from:])
    return "".join(out)


__all__ = ["strip_osc_sequences"]
