"""Click resolution for the bar, plus the bar's placement names.

``resolve_click`` maps a click on the open bar to the action it means; it reads
the bar's drawn design (``dodaios.ui.dodaiosbar.design``), so it stays in ui.

Drag/click thresholds, placement geometry and the saved ``[jarvisbar]`` position
live in :mod:`dodaios.desktop_shell.bar_placement`, below ui, so a lower layer can
read the bar's position. They are re-exported here as the same objects.
"""

from __future__ import annotations

from dodaios.desktop_shell.bar_placement import (
    PLACEMENT,
    WorkArea,
    clamp_to_screen,
    clamp_to_work_area,
    classify_release,
    default_bar_spot,
    default_bottom_center,
    is_drag,
    load_jarvisbar_position,
    load_jarvisbar_relative,
    project_relative,
    relative_within,
    save_jarvisbar_position,
)

# Dependency-free import (no numpy/PIL): this module stays cheap enough for the
# IPC proxy and the pure unit tests.
from dodaios.ui.dodaiosbar.modes import ACTIVE_VOICE_MODES, DICTATION_MODES, MODES, NOTICE_MODES

__all__ = [
    "PLACEMENT",
    "WorkArea",
    "clamp_to_screen",
    "clamp_to_work_area",
    "classify_release",
    "default_bar_spot",
    "default_bottom_center",
    "is_drag",
    "load_jarvisbar_position",
    "load_jarvisbar_relative",
    "project_relative",
    "relative_within",
    "resolve_click",
    "save_jarvisbar_position",
]


def resolve_click(
    x: float,
    width: int,
    mode: str,
    *,
    hovered: bool = False,
    pill_w: float | None = None,
    prompt_mode: bool = False,
    y: float | None = None,
) -> str:
    """Map a click at window point ``(x, y)`` to the bar action it means.

    The click resolves against the OPEN bar (a press always opens it), so the
    controls are exactly the ones drawn under the pointer:

    - microphone → ``"mute"``, speaker → ``"speaker"``, sparkle →
      ``"prompt_mode_toggle"``, chat bubble → ``"compose"``;
    - the centre of an idle bar → ``"talk"`` (start a conversation);
    - the X of a running conversation → ``"hangup"``; the centre of a running
      conversation does nothing, so a stray click never ends a call;
    - while dictating, the X or the centre → ``"dictation_stop"``;
    - a notice is not a control → ``"none"``.

    ``width`` is the window width the click was measured in; it fixes the
    scale, so a bar resized by the "Bar size" slider still resolves right.
    Without ``y`` the click counts as one on the bar's body (the centre).
    """
    del hovered, pill_w
    from dodaios.ui.dodaiosbar import design

    if mode in NOTICE_MODES:
        return "none"
    scale = max(0.05, float(width) / design.WINDOW_W)
    state = design.BarState(
        mode=mode if mode in MODES else "idle", hovered=True, prompt_mode=bool(prompt_mode)
    )
    if y is None:
        # A click without a height is a click on the bar's body: the centre.
        point = design.control_center("center", state, scale)
        if point is None:
            return "none"
        x, y = point
    control = design.hit_test(x, y, state, scale)
    if control is None:
        return "none"
    if mode in DICTATION_MODES:
        return "dictation_stop" if control in ("center", "close") else "none"
    active = mode in ACTIVE_VOICE_MODES
    if control == "close":
        return "hangup" if active else "none"
    if control == "center":
        return "none" if active else "talk"
    return {
        "mic": "mute",
        "speaker": "speaker",
        "prompt": "prompt_mode_toggle",
        "compose": "compose",
    }.get(control, "none")
