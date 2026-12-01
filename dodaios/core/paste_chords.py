"""Paste chord names, the keys a recorded chord may use, and how a saved value is normalised.

Pure tables and one pure function, below ``dodaios.dictation.insert`` (which re-exports
them) so the dictation config validator can fold a saved chord without importing it.
"""

from __future__ import annotations

#: Paste chords by name. ``auto`` resolves per platform at call time.
#: Ctrl+V is wrong in many terminals (it is an interrupt or a literal there),
#: which is why the two alternatives exist as an explicit user choice.
#:
#: These four are the CURATED set: every one of them is a chord that means
#: "paste" somewhere real, so when it is sent and no error comes back, calling
#: the result ``inserted`` is a claim we are entitled to make. A user-recorded
#: chord carries no such warrant — see :data:`CUSTOM_CHORD_KEYS` below.
PASTE_CHORDS: dict[str, list[str]] = {
    "ctrl_v": ["ctrl", "v"],
    "ctrl_shift_v": ["ctrl", "shift", "v"],
    "shift_insert": ["shift", "insert"],
    "cmd_v": ["cmd", "v"],
}

#: Modifier tokens a custom paste chord may use, mapped to their canonical
#: spelling. ``cmd`` and ``win`` stay apart on purpose: both resolve on both
#: actuator backends, and folding one into the other would make the UI show a
#: Mac user "Win" (or a Windows user "Cmd") for the key they actually pressed.
CUSTOM_CHORD_MODIFIERS: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "option": "alt",
    "menu": "alt",
    "shift": "shift",
    "win": "win",
    "windows": "win",
    "lwin": "win",
    "cmd": "cmd",
    "command": "cmd",
    "meta": "cmd",
    "super": "cmd",
}

#: Canonical modifier order, so ``v+shift+ctrl`` and ``ctrl+shift+v`` are the
#: same stored value rather than two configs that behave identically and look
#: different in the UI.
_MODIFIER_ORDER: tuple[str, ...] = ("ctrl", "alt", "shift", "win", "cmd")

#: Non-modifier tokens a custom paste chord may use, mapped to their canonical
#: spelling. Deliberately the INTERSECTION of what both actuator backends can
#: send (``dodaios/cu/actuate/windows.py::_VK_TABLE`` and
#: ``dodaios/cu/actuate/posix.py::_pynput_key_table``): a chord accepted here
#: cannot be one that works on Windows and raises ``Unknown key`` on Linux —
#: which would turn every paste on that host into a clipboard fallback. The
#: numpad / add / subtract / decimal keys exist only in the Windows table, so
#: they are refused rather than accepted-and-broken.
CUSTOM_CHORD_KEYS: dict[str, str] = {
    **{letter: letter for letter in "abcdefghijklmnopqrstuvwxyz"},
    **{digit: digit for digit in "0123456789"},
    **{f"f{i}": f"f{i}" for i in range(1, 13)},
    "esc": "esc",
    "escape": "esc",
    "enter": "enter",
    "return": "enter",
    "tab": "tab",
    "space": "space",
    "spacebar": "space",
    "backspace": "backspace",
    "back": "backspace",
    "delete": "delete",
    "del": "delete",
    "insert": "insert",
    "ins": "insert",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "pgup": "pageup",
    "pagedown": "pagedown",
    "pgdn": "pagedown",
    "left": "left",
    "up": "up",
    "right": "right",
    "down": "down",
}


def normalize_paste_chord(value: str) -> tuple[str, str]:
    """``(canonical_value, problem)`` for one configured paste chord.

    ``problem`` is ``""`` when the value was understood, otherwise a
    user-facing English sentence explaining what is wrong with it. The
    canonical value is always usable — an unusable input degrades to ``auto``
    rather than raising, because a hand-edited config must never fail
    validation (AP-16) and a bad value must never cost someone a dictation.

    Three shapes are accepted:

    * ``auto`` (and empty) — resolved per platform at paste time;
    * one of the curated :data:`PASTE_CHORDS` names (``ctrl_shift_v``, …);
    * a recorded combo written with ``+`` (``ctrl+shift+insert``). It is
      canonicalized — aliases folded, modifiers ordered — and, when it happens
      to spell out a curated chord, reported under the curated NAME so the two
      spellings cannot behave differently.
    """
    text = str(value or "").strip().lower()
    if not text or text == "auto":
        return "auto", ""
    if text in PASTE_CHORDS:
        return text, ""
    if "+" not in text:
        return "auto", (
            f"'{value}' is not a paste shortcut. Pick one of the offered "
            "shortcuts, or record a combination such as Ctrl+Shift+V."
        )

    modifiers: list[str] = []
    keys: list[str] = []
    for raw in text.split("+"):
        token = raw.strip()
        if not token:
            continue
        if token in CUSTOM_CHORD_MODIFIERS:
            canonical = CUSTOM_CHORD_MODIFIERS[token]
            if canonical not in modifiers:
                modifiers.append(canonical)
            continue
        if token in CUSTOM_CHORD_KEYS:
            canonical = CUSTOM_CHORD_KEYS[token]
            if canonical not in keys:
                keys.append(canonical)
            continue
        return "auto", (
            f"'{token}' is not a key this computer can send. Use letters, "
            "digits, F1–F12, the arrow keys, or Enter / Tab / Space / "
            "Insert / Delete / Home / End / Page Up / Page Down."
        )

    if not keys:
        return "auto", ("A paste shortcut needs a real key, not only Ctrl / Alt / Shift.")

    ordered = [m for m in _MODIFIER_ORDER if m in modifiers] + keys
    for name, chord in PASTE_CHORDS.items():
        if chord == ordered:
            # Recorded by hand but identical to a curated chord: store it under
            # the curated name so it also gets the curated chord's honesty.
            return name, ""
    return "+".join(ordered), ""
