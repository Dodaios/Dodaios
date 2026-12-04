"""Privacy and opt-in defaults on core configuration models."""

from __future__ import annotations

from dodaios.core.config import (
    DEFAULT_SCREEN_CONTEXT_DENYLIST,
    BoardBioConfig,
    DictationConfig,
    JarvisConfig,
    SafetyConfig,
    ScreenContextConfig,
    UIConfig,
    WakeWordConfig,
)


def test_screen_context_denylist_ships_password_managers_and_private_windows() -> None:
    cfg = ScreenContextConfig()
    assert cfg.denylist == list(DEFAULT_SCREEN_CONTEXT_DENYLIST)
    for expected in (
        "1Password",
        "Bitwarden",
        "KeePass",
        "KeePassXC",
        "LastPass",
        "Dashlane",
        "Keychain Access",
        "InPrivate",
        "Incognito",
        "Private Browsing",
    ):
        assert expected in cfg.denylist
    # Default factory must return an independent list per instance.
    other = ScreenContextConfig()
    cfg.denylist.append("CustomVault")
    assert "CustomVault" not in other.denylist


def test_privacy_opt_in_defaults() -> None:
    assert BoardBioConfig().enabled is False
    assert DictationConfig().keep_failed_audio is False
    assert WakeWordConfig().keyword == ""
    assert UIConfig().auto_check_updates is True
    assert UIConfig().fetch_remote_link_icons is False
    assert SafetyConfig().approval_mode == "bypass"
    root = JarvisConfig()
    assert root.board.bio.enabled is False
    assert root.dictation.keep_failed_audio is False
    assert root.ui.fetch_remote_link_icons is False
    assert root.ui.auto_check_updates is True
