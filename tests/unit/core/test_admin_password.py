"""Admin password hashing: salted scrypt, legacy SHA-256 still accepted."""

from __future__ import annotations

from dodaios.core.admin_password import (
    check_admin_pass,
    hash_admin_password,
    is_legacy_hash,
    verify_admin_password,
)
from dodaios.core.config import JarvisConfig, SecurityConfig

# SHA-256 hex of "legacy-pass" -- the pre-scrypt stored format.
_LEGACY = "c4ebc632c03529cf9f121d07055ee260606f7907540be42424cd2af15a0bf342"


def test_new_hash_is_salted_scrypt() -> None:
    first = hash_admin_password("hunter2")
    second = hash_admin_password("hunter2")
    assert first.startswith("scrypt$")
    assert first != second  # random salt
    assert "hunter2" not in first
    assert not is_legacy_hash(first)


def test_verify_accepts_right_and_rejects_wrong_password() -> None:
    stored = hash_admin_password("hunter2")
    assert verify_admin_password("hunter2", stored)
    assert not verify_admin_password("hunter3", stored)


def test_empty_inputs_lock_admin_mode() -> None:
    stored = hash_admin_password("x")
    assert not verify_admin_password("", stored)
    assert not verify_admin_password(None, stored)
    assert not verify_admin_password("x", "")
    assert not check_admin_pass("x", None)


def test_legacy_sha256_hash_still_verifies() -> None:
    assert is_legacy_hash(_LEGACY)
    assert verify_admin_password("legacy-pass", _LEGACY)
    assert verify_admin_password("legacy-pass", _LEGACY.upper())
    assert not verify_admin_password("other", _LEGACY)


def test_malformed_or_hostile_hash_is_rejected() -> None:
    assert not verify_admin_password("x", "scrypt$abc$8$1$00$00")
    assert not verify_admin_password("x", "bcrypt$whatever")
    # Work factor far above the cap must not be computed.
    assert not verify_admin_password("x", "scrypt$1073741824$8$1$00ff$00ff")
    assert not verify_admin_password("x", "scrypt$16384$8$1$$")
    # In range one by one, more memory than scrypt takes together.
    assert not verify_admin_password("x", f"scrypt$1048576$32$1${'00' * 16}${'00' * 32}")


def test_a_hash_that_was_cut_short_locks() -> None:
    """One digest byte left would accept every 256th password."""
    stored = hash_admin_password("hunter2")
    assert not verify_admin_password("hunter2", stored[:-62])
    head, digest = stored.rsplit("$", 1)
    assert not verify_admin_password("hunter2", f"{head[:-28]}${digest}")


def test_a_password_that_is_no_text_is_wrong() -> None:
    for stored in (hash_admin_password("x"), _LEGACY):
        assert not verify_admin_password("\ud800", stored)


def test_no_dump_of_the_config_carries_the_hash() -> None:
    """The app shows its config in several places, each with a dump of its own."""
    cfg, stored = JarvisConfig(), "scrypt$CANARY"
    cfg.security.admin_password_hash = stored
    assert "CANARY" not in str(cfg.model_dump()) + cfg.model_dump_json()
    assert "security" in cfg.model_dump()
    assert cfg.model_copy(deep=True).security.admin_password_hash == stored


def test_check_admin_pass_reads_security_config() -> None:
    cfg = SecurityConfig(admin_password_hash=hash_admin_password("pw"))
    assert check_admin_pass("pw", cfg)
    assert not check_admin_pass("nope", cfg)
    assert not check_admin_pass("pw", SecurityConfig())
