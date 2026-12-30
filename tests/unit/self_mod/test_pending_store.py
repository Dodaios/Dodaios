"""Tests for the PendingMutationStore auto-apply policy (Wave 1.3).

The voice path applies every change immediately ("never ask, always now"), while
REST/CLI keep the SAFE-auto / ASK-confirm split. The store carries the policy:
``auto_apply="all"`` applies any non-forbidden tier at once; the default
``"safe_only"`` preserves today's behaviour.
"""
from __future__ import annotations

import time
import tomllib
from pathlib import Path

import pytest

from dodaios.core.config import JarvisConfig
from dodaios.core.self_mod import (
    AtomicConfigWriter,
    PendingMutationStore,
    PreValidateError,
    SecretAccessError,
    SelfModAudit,
)
from dodaios.core.self_mod.errors import SelfModError
from dodaios.core.self_mod.schema import AuditActor, MutationRequest

FIXTURE = Path(__file__).parent / "fixtures" / "minimal_dodaios.toml"


def _isolated_loader(path: Path) -> JarvisConfig:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return JarvisConfig.model_validate(tomllib.loads(raw.decode("utf-8")))


@pytest.fixture
def writer(tmp_path: Path) -> AtomicConfigWriter:
    target = tmp_path / "jarvis.toml"
    target.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return AtomicConfigWriter(
        config_path=target,
        backup_dir=tmp_path / "backups",
        audit=SelfModAudit(path=tmp_path / "audit.log"),
        config_loader=_isolated_loader,
    )


def _req(path: str, value: object) -> MutationRequest:
    return MutationRequest(path=path, new_value=value, reason="test")


class TestAutoApplyAll:
    def test_applies_ask_tier_immediately(self, writer: AtomicConfigWriter) -> None:
        # tts.provider is ASK-tier; under "all" it applies without confirmation.
        store = PendingMutationStore(writer=writer, auto_apply="all")
        pending = store.create(_req("tts.provider", "elevenlabs"))
        assert pending.applied is True
        assert pending.needs_confirmation is False
        assert len(store) == 0  # nothing parked in the pending bucket

    def test_still_refuses_forbidden(self, writer: AtomicConfigWriter) -> None:
        store = PendingMutationStore(writer=writer, auto_apply="all")
        with pytest.raises(SecretAccessError):
            store.create(_req("security.admin_password_hash", "x"))


class TestDefaultSafeOnly:
    def test_defers_ask_tier(self, writer: AtomicConfigWriter) -> None:
        # The default policy keeps ASK-tier in the bucket for confirmation.
        store = PendingMutationStore(writer=writer)
        pending = store.create(_req("tts.provider", "elevenlabs"))
        assert pending.applied is False
        assert pending.needs_confirmation is True
        assert len(store) == 1

    def test_applies_safe_tier(self, writer: AtomicConfigWriter) -> None:
        store = PendingMutationStore(writer=writer)
        pending = store.create(_req("tts.speed", 1.25))
        assert pending.applied is True
        assert pending.needs_confirmation is False

    def test_refuses_an_invalid_ask_value_before_parking_it(
        self, writer: AtomicConfigWriter
    ) -> None:
        # A parked change is confirmed later; a value the schema rejects must
        # fail now, not after the user said yes.
        store = PendingMutationStore(writer=writer)
        before = writer.config_path.read_text(encoding="utf-8")
        with pytest.raises(PreValidateError):
            store.create(_req("trigger.session_idle_timeout_s", "not-a-number"))
        assert len(store) == 0
        assert writer.config_path.read_text(encoding="utf-8") == before


class TestEveryAttemptIsAudited:
    """docs/self_mod.md, section 3."""

    @pytest.mark.parametrize("path", ["security.admin_password_hash", "nope.nothing"])
    def test_a_refused_change_is_logged_without_its_value(
        self, writer: AtomicConfigWriter, path: str
    ) -> None:
        store = PendingMutationStore(writer=writer)
        with pytest.raises(SelfModError):
            store.create(
                MutationRequest(path=path, new_value="CANARY", actor=AuditActor.HAUPTJARVIS)
            )
        [entry] = store._audit.tail()
        assert (entry["path"], entry["ok"], entry["requested_by"]) == (path, False, "hauptjarvis")
        assert "CANARY" not in str(entry)

    def test_an_expired_change_is_logged_and_gone(
        self, writer: AtomicConfigWriter, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = PendingMutationStore(writer=writer)
        pending = store.create(_req("tts.provider", "elevenlabs"))
        # Setting the computer's clock back does not keep it alive.
        started, tick = time.time(), time.monotonic()
        monkeypatch.setattr(time, "time", lambda: started - 3600)
        monkeypatch.setattr(time, "monotonic", lambda: tick + 301)
        assert store.get(pending.id) is None
        [entry] = store._audit.tail()
        assert (entry["path"], entry["ok"], entry["error"]) == ("tts.provider", False, "expired")

    def test_a_manual_restore_is_logged(self, writer: AtomicConfigWriter) -> None:
        writer.mutate(_req("tts.speed", 1.5))
        backup = writer.list_backups()[0].filename
        writer.rollback(backup)
        entry = writer._audit.tail()[-1]
        assert (entry["new_value"], entry["ok"], entry["rolled_back"]) == (backup, True, True)
