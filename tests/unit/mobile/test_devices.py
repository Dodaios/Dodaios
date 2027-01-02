"""Pairing codes are one-use and short-lived; tokens are revocable and never stored."""

from __future__ import annotations

import pytest

from dodaios.mobile import devices as mod
from dodaios.mobile.devices import MobileDevices, PairingError, PushSubscription, normalize_code


@pytest.fixture
def store(tmp_path):
    return MobileDevices(tmp_path / "mobile" / "devices.json")


def test_redeem_once_then_the_code_is_spent(store: MobileDevices) -> None:
    code = store.issue_code()["code"]
    assert store.open_codes() == 1
    device, token = store.redeem(code, "My phone", user_agent="Mobile Safari")
    assert token.startswith("mdt_") and device.name == "My phone"
    assert store.authenticate(token) is not None
    assert store.open_codes() == 0
    with pytest.raises(PairingError) as spent:
        store.redeem(code, "Again")
    assert spent.value.status == 401


def test_token_is_never_written_to_disk_only_its_digest(store: MobileDevices) -> None:
    code = store.issue_code()["code"]
    _device, token = store.redeem(code, "Phone")
    text = store.path.read_text(encoding="utf-8")
    assert token not in text and code not in text
    assert store.authenticate("mdt_" + "x" * 43) is None
    assert store.authenticate(None) is None
    assert store.authenticate("") is None


def test_codes_are_typeable_and_normalised(store: MobileDevices) -> None:
    code = store.issue_code()["code"]
    assert len(code) == 10 and code.isupper()
    assert not set(code) & set("01IO")
    spaced = " ".join(code.lower()[i : i + 5] for i in (0, 5))
    assert normalize_code(spaced) == code
    device, _token = store.redeem(spaced, "Phone")
    assert device.id


def test_expired_codes_are_swept(store: MobileDevices, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    code = store.issue_code()["code"]
    now[0] += mod.CODE_TTL_S + 1
    assert store.open_codes() == 0
    with pytest.raises(PairingError):
        store.redeem(code, "Late")


def test_too_many_wrong_codes_drop_every_open_code(store: MobileDevices) -> None:
    store.issue_code()
    for _ in range(mod.MAX_FAILED_ATTEMPTS):
        with pytest.raises(PairingError):
            store.redeem("WRONG", "x")
    assert store.open_codes() == 0


def test_revoke_forgets_token_and_push(store: MobileDevices) -> None:
    device, token = store.redeem(store.issue_code()["code"], "Phone")
    store.set_push(
        device.id,
        PushSubscription(endpoint="https://push.example/abc", p256dh="k" * 32, auth="a" * 16),
    )
    assert store.push_targets()[0].id == device.id
    assert store.public_devices()[0]["push"] is True
    assert "endpoint" not in store.public_devices()[0]
    assert store.revoke(device.id) is True
    assert store.authenticate(token) is None
    assert store.push_targets() == []
    assert store.revoke(device.id) is False


def test_rename_and_touch(store: MobileDevices) -> None:
    device, _token = store.redeem(store.issue_code()["code"], "Phone")
    renamed = store.rename(device.id, "  Ruby's phone ")
    assert renamed.name == "Ruby's phone"
    store.touch(device.id)  # within a minute of pairing: no rewrite, no error
    with pytest.raises(PairingError) as missing:
        store.rename("nope", "x")
    assert missing.value.status == 404


def test_survives_a_new_store_instance(store: MobileDevices) -> None:
    _device, token = store.redeem(store.issue_code()["code"], "Phone")
    again = MobileDevices(store.path)
    assert again.authenticate(token) is not None
    assert again.open_codes() == 0  # codes are process-local


# ------------------------------------------------------------- V1 grants


def test_redeem_binds_the_code_session_snapshot_into_a_restricted_grant(
    store: MobileDevices,
) -> None:
    issued = store.issue_code(session_ids=["s1", "s2", "s1"])
    device, token = store.redeem(issued["code"], "Phone")
    assert device.policy_version == mod.POLICY_VERSION
    assert device.session_ids == ["s1", "s2"]
    assert device.credential_epoch == 1
    assert set(device.capabilities) == set(mod.GRANTED_CAPABILITIES)
    assert device.issued_at > 0 and device.expires_at == pytest.approx(
        device.issued_at + mod.GRANT_TTL_S
    )
    assert device.last_activity_at == pytest.approx(device.issued_at)
    assert device.is_restricted() and device.has_decision_grant()
    assert store.authenticate(token) is not None


def test_issue_code_rejects_malformed_session_ids(store: MobileDevices) -> None:
    for bad in (
        [""],
        ["x" * 200],
        [str(i) for i in range(mod.MAX_SESSION_IDS + 1)],
        "not-a-list",
        [1],
        [None],
    ):
        with pytest.raises(PairingError) as exc:
            store.issue_code(session_ids=bad)  # type: ignore[arg-type]
        assert exc.value.status == 422


def test_grant_expires_absolutely_after_seven_days(
    store: MobileDevices, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1_000.0]
    monkeypatch.setattr(mod.time, "time", lambda: now[0])
    _device, token = store.redeem(store.issue_code()["code"], "Phone")
    now[0] += mod.GRANT_TTL_S + 1
    assert store.authenticate(token) is None


def test_grant_expires_after_a_day_without_activity(
    store: MobileDevices, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1_000.0]
    monkeypatch.setattr(mod.time, "time", lambda: now[0])
    device, token = store.redeem(store.issue_code()["code"], "Phone")
    now[0] += 23 * 3600
    store.touch(device.id)  # activity keeps the grant alive
    assert store.authenticate(token) is not None
    now[0] += mod.GRANT_IDLE_S + 1
    assert store.authenticate(token) is None


def test_legacy_record_keeps_self_service_but_no_decision_authority(
    store: MobileDevices,
) -> None:
    token = "mdt_" + "legacy" * 6
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(
        '{"devices":[{"id":"old1","name":"Old phone","digest":"'
        + mod._digest(token)
        + '","created_at":1.0,"last_seen_at":0.0,"user_agent":"","push":null}]}',
        encoding="utf-8",
    )
    device = store.authenticate(token)
    assert device is not None
    assert not device.is_restricted()
    assert not device.has_decision_grant()
    assert device.public()["policy"] == "legacy"


def test_unknown_policy_version_has_no_decision_authority(
    store: MobileDevices,
) -> None:
    _device, token = store.redeem(store.issue_code()["code"], "Phone")
    raw = store.path.read_text(encoding="utf-8").replace(
        mod.POLICY_VERSION, "mobile_future_v9"
    )
    store.path.write_text(raw, encoding="utf-8")
    device = MobileDevices(store.path).authenticate(token)
    assert device is not None
    assert device.policy_version == "mobile_future_v9"
    assert not device.is_restricted() and not device.has_decision_grant()


def test_a_phone_cannot_widen_its_own_grant(store: MobileDevices) -> None:
    issued = store.issue_code(session_ids=["s1"])
    device, _token = store.redeem(issued["code"], "Phone")
    # There is no grant-mutation API a token holder can reach: rename touches
    # only the display name and leaves the grant fields alone.
    renamed = store.rename(device.id, "New name")
    assert renamed.session_ids == ["s1"]
    assert renamed.policy_version == mod.POLICY_VERSION


def test_presence_marks_an_open_phone_and_expires(store: MobileDevices) -> None:
    device, _token = store.redeem(store.issue_code()["code"], "Phone")
    assert not store.is_present(device.id)
    store.note_presence(device.id)
    assert store.is_present(device.id)
    # An expiry in the past reads as gone; presence is a hint, not a record.
    store._presence[device.id] = 0.0  # noqa: SLF001
    assert not store.is_present(device.id)


def test_new_pairings_carry_the_lead_chat_grant(store: MobileDevices) -> None:
    device, _token = store.redeem(store.issue_code()["code"], "Phone")
    assert device.has_lead_chat()
    assert "lead.chat" in device.public()["capabilities"]
