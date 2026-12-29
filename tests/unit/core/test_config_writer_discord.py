"""add_discord_allowed_user_id writes the nested [integrations.discord] list.

Mirrors test_config_writer_telegram.py: a wrong key or a broken nested-table
write would break boot (config-drift bug class), so this exercises the real
tomlkit round-trip against a temp file.
"""

import tomllib

from dodaios.core.config_writer import (
    add_discord_allowed_user_id,
    lock_channel_to_owner,
    set_discord_enabled,
)


def test_add_allowed_user_id_creates_nested_table_and_list(tmp_path):
    cfg = tmp_path / "jarvis.toml"
    cfg.write_text('[brain]\nprimary = "gemini"\n', encoding="utf-8")

    add_discord_allowed_user_id(12345, path=cfg)

    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["integrations"]["discord"]["allowed_user_ids"] == [12345]
    # untouched sections survive
    assert data["brain"]["primary"] == "gemini"


def test_add_allowed_user_id_never_joins_an_owner(tmp_path):
    cfg = tmp_path / "jarvis.toml"
    cfg.write_text(
        "[integrations.discord]\nallowed_user_ids = [12345]\n",
        encoding="utf-8",
    )

    assert add_discord_allowed_user_id(12345, path=cfg) is True  # already present → no dup
    assert add_discord_allowed_user_id(67890, path=cfg) is False

    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["integrations"]["discord"]["allowed_user_ids"] == [12345]


def test_creates_config_when_missing(tmp_path):
    # M1 (headless VPS): in-app writers create the config if absent, not raise.
    p = tmp_path / "absent.toml"
    add_discord_allowed_user_id(1, path=p)
    assert p.exists()


def test_set_discord_enabled_creates_nested_table(tmp_path):
    cfg = tmp_path / "jarvis.toml"
    cfg.write_text('[brain]\nprimary = "gemini"\n', encoding="utf-8")

    set_discord_enabled(True, path=cfg)

    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["integrations"]["discord"]["enabled"] is True
    assert data["brain"]["primary"] == "gemini"


def test_set_discord_enabled_toggles_and_preserves_siblings(tmp_path):
    cfg = tmp_path / "jarvis.toml"
    cfg.write_text(
        "[integrations.discord]\nenabled = true\nallowed_user_ids = [42]\n",
        encoding="utf-8",
    )

    set_discord_enabled(False, path=cfg)

    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["integrations"]["discord"]["enabled"] is False
    assert data["integrations"]["discord"]["allowed_user_ids"] == [42]


def test_owner_lock_writes_owner_and_pairing_flag(tmp_path):
    cfg = tmp_path / "jarvis.toml"
    cfg.write_text(
        "[integrations.discord]\nenabled = true\nallowed_user_ids = [999]\n", encoding="utf-8"
    )

    lock_channel_to_owner("discord", 111, path=cfg)

    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["integrations"]["discord"]["allowed_user_ids"] == [111]
    assert data["integrations"]["discord"]["pair_on_first_dm"] is False
    assert data["integrations"]["discord"]["enabled"] is True


def test_set_discord_enabled_creates_config_when_missing(tmp_path):
    p = tmp_path / "absent.toml"
    set_discord_enabled(True, path=p)
    assert p.exists()
