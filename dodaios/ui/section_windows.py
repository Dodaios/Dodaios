"""Desktop window identities and initial tool window geometry."""

from typing import Any

WINDOW_GROUPS: dict[str, tuple[str, ...]] = {
    "agentic-ide": ("agentic-ide", "agentic-ide-classic", "chat-workspace"),
    "settings": (
        "settings", "taskbar", "languages", "profile", "agent-instructions",
        "socials", "apikeys", "telephony", "telephony-setup", "computers",
        "appshots", "shortcuts", "voice-shortcuts", "designs", "phone",
        "notifications", "trust", "costs", "feedback",
    ),
    "plugins": ("plugins", "mcps", "skills"),
    "clis": ("clis", "cli-test-hub"),
}

SECTION_WINDOW_TITLES = {
    "agentic-ide": "Agentic IDE",
    "agents": "Agents",
    "settings": "Settings",
    "plugins": "Plugins",
    "clis": "CLIs",
    "docs": "Docs",
    "memory": "Wiki",
    "board": "Board",
    "sessions": "Sessions",
    "marketplace": "Marketplace",
}


def section_window(view: str) -> str:
    """Resolve a tab to its owning window without changing its navigation id."""
    return next((owner for owner, tabs in WINDOW_GROUPS.items() if view in tabs), view)


#: The smallest appshot editor window that still shows every toolbar button.
EDITOR_MIN_SIZE = (900, 600)


def detached_window_size(view: str, screen: tuple[int, int] | None) -> tuple[int, int]:
    """The chat sits above the bar. The editor takes about 40% of the screen width."""
    if view == "quick-chat":
        return 424, 476
    if view == "canopy":
        # Leave room for the desktop frame and taskbar on small displays.
        w, h = screen or (1440, 900)
        return max(800, min(1440, w - 80)), max(520, min(858, h - 100))
    if view != "appshot-editor" or not screen:
        return 1100, 750
    screen_w, screen_h = screen
    width = min(screen_w, max(EDITOR_MIN_SIZE[0], int(screen_w * 0.4)))
    height = min(screen_h, max(EDITOR_MIN_SIZE[1], int(screen_h * 0.46)))
    return width, height


def detached_window_path(requested: str, owner: str, query: str) -> str:
    """Deep-link to the requested view while retaining its native window identity."""
    suffix = f"&{query}" if query else ""
    identity = f"&window={owner}" if requested != owner else ""
    return f"/?view={requested}&solo=1{identity}{suffix}"


def bar_anchor(app: Any, view: str) -> dict[str, int] | None:
    if view != "quick-chat":
        return None
    bar = getattr(app, "_orb", None)
    anchor = getattr(bar, "chat_anchor", None)
    return anchor() if callable(anchor) else None


def set_chat_expanded(app: Any, expanded: bool) -> None:
    """Only take over from a live bar, never enable a disabled overlay."""
    bar = getattr(app, "_orb", None)
    setter = getattr(bar, "set_chat_expanded", None)
    if callable(setter):
        setter(expanded)


def bind_bar_visibility(app: Any, window: Any) -> None:
    """Keep the original bar until the webview is ready and restore it on native minimize."""
    for name, state in (("loaded", True), ("minimized", False), ("restored", True)):
        event = getattr(window.events, name, None)
        if event is not None:
            event += lambda expanded=state: set_chat_expanded(app, expanded)


def detached_window_options(
    view: str, screen: tuple[int, int] | None, anchor: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Keep the compact chat above other apps, clear of the bar and taskbar."""
    width, height = detached_window_size(view, screen)
    options: dict[str, Any] = {"width": width, "height": height, "min_size": (800, 520)}
    if view == "quick-chat":
        options.update(min_size=(340, 360), on_top=True)
        if anchor:
            x = anchor["x"] + (anchor["width"] - width) // 2
            y = anchor["y"] + anchor["height"] - height
            if screen and 0 <= anchor["x"] < screen[0] and 0 <= anchor["y"] < screen[1]:
                x = max(0, min(x, screen[0] - width))
                y = max(0, min(y, screen[1] - height))
            options.update(x=x, y=y)
        elif screen:
            options.update(x=max(0, (screen[0] - width) // 2), y=max(0, screen[1] - height - 108))
    return options
