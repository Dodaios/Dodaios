"""The default overlay style and the older style names that still map onto it.

Pure data below ``dodaios.ui.overlay_styles`` (which re-exports both names), so the
config validator can fold a saved legacy value without importing the UI.
"""

from __future__ import annotations

#: The slim always-available bar (the default).
BAR_STYLE = "jarvis_bar"

#: Values older installs may still carry in ``jarvis.toml`` (or an old frontend
#: bundle may still PUT), mapped onto what they mean today. ``whisper_bar`` was
#: renamed to drop a trademarked word; ``orb`` was the removed procedural
#: renderer. ``pet`` and ``mascot`` were the desktop pet styles: pets live in
#: the app only now (docs/pets.md), so those installs get the bar.
LEGACY_STYLE_ALIASES: dict[str, str] = {
    "whisper_bar": BAR_STYLE,
    "orb": BAR_STYLE,
    "pet": BAR_STYLE,
    "mascot": BAR_STYLE,
}
