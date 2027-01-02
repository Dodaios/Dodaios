"""Unit tests for WebAuthn / Passkey approval verification & REST routes."""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.security.webauthn import (
    WebAuthnChallengeError,
    WebAuthnReplayError,
    WebAuthnStore,
    WebAuthnVerificationError,
    b64url_encode,
)
from dodaios.ui.web.control_auth import require_control_key_or_session
from dodaios.ui.web.webauthn_routes import router as webauthn_router

RP_ID = "localhost"
ORIGIN = "http://localhost:47821"


def _make_auth_data(rp_id: str, flags: int = 0x05, sign_count: int = 1) -> bytes:
    return hashlib.sha256(rp_id.encode("utf-8")).digest() + struct.pack(">BI", flags, sign_count)


def _make_client_data(kind: str, challenge: str, origin: str = ORIGIN) -> bytes:
    return json.dumps(
        {"type": kind, "challenge": challenge, "origin": origin},
        separators=(",", ":"),
    ).encode("utf-8")


def _encode_cose_p256(pub_key: ec.EllipticCurvePublicKey) -> bytes:
    nums = pub_key.public_numbers()
    x = nums.x.to_bytes(32, "big")
    y = nums.y.to_bytes(32, "big")
    # CBOR map(5): {1: 2, 3: -7, -1: 1, -2: bstr(32), -3: bstr(32)}
    return (
        b"\xa5"
        + b"\x01\x02"
        + b"\x03\x26"
        + b"\x20\x01"
        + b"\x21\x58\x20"
        + x
        + b"\x22\x58\x20"
        + y
    )


def _sign_assertion(
    priv_key: ec.EllipticCurvePrivateKey,
    auth_data: bytes,
    client_data: bytes,
    *,
    raw_p1363: bool = False,
) -> bytes:
    payload = auth_data + hashlib.sha256(client_data).digest()
    der_sig = priv_key.sign(payload, ec.ECDSA(hashes.SHA256()))
    if not raw_p1363:
        return der_sig
    r, s = decode_dss_signature(der_sig)
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def _register_ephemeral(
    store: WebAuthnStore,
    *,
    cred_id: str = "cred-owner-1",
    key_format: str = "spki",
    label: str = "Owner YubiKey",
) -> tuple[ec.EllipticCurvePrivateKey, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key()
    if key_format == "spki":
        pub_bytes = pub.public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    elif key_format == "sec1":
        pub_bytes = pub.public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
    elif key_format == "cose":
        pub_bytes = _encode_cose_p256(pub)
    else:
        raise ValueError(key_format)

    opts = store.begin_registration(rp_id=RP_ID, origin=ORIGIN)
    client_data = _make_client_data("webauthn.create", opts["challenge"])
    auth_data = _make_auth_data(RP_ID, flags=0x05, sign_count=0)
    cred_id_b64 = b64url_encode(cred_id.encode("utf-8"))
    store.complete_registration(
        credential_id=cred_id_b64,
        client_data_json_b64=b64url_encode(client_data),
        public_key_b64=b64url_encode(pub_bytes),
        expected_rp_id=RP_ID,
        expected_origin=ORIGIN,
        label=label,
        authenticator_data_b64=b64url_encode(auth_data),
        transports=["internal"],
    )
    return priv, cred_id_b64


@pytest.mark.parametrize("key_format", ["spki", "sec1", "cose"])
@pytest.mark.parametrize("raw_p1363", [False, True])
def test_register_and_verify_assertion_formats(
    tmp_path: Path, key_format: str, raw_p1363: bool
) -> None:
    store = WebAuthnStore(tmp_path / "webauthn.db")
    priv, cred_id = _register_ephemeral(store, key_format=key_format)

    challenge_opts = store.begin_challenge(
        rp_id=RP_ID, origin=ORIGIN, action_summary="Approve production deploy"
    )
    client_data = _make_client_data("webauthn.get", challenge_opts["challenge"])
    auth_data = _make_auth_data(RP_ID, flags=0x05, sign_count=1)
    sig = _sign_assertion(priv, auth_data, client_data, raw_p1363=raw_p1363)

    result = store.verify_assertion(
        credential_id=cred_id,
        client_data_json_b64=b64url_encode(client_data),
        authenticator_data_b64=b64url_encode(auth_data),
        signature_b64=b64url_encode(sig),
        expected_rp_id=RP_ID,
        expected_origin=ORIGIN,
        require_user_verification=True,
    )
    assert result.verified is True
    assert result.credential_id == cred_id
    assert result.sign_count == 1
    assert result.user_verified is True
    assert result.action_summary == "Approve production deploy"


def test_single_use_challenge_blocks_replay(tmp_path: Path) -> None:
    store = WebAuthnStore(tmp_path / "webauthn.db")
    priv, cred_id = _register_ephemeral(store)

    opts = store.begin_challenge(rp_id=RP_ID, origin=ORIGIN)
    client_data = _make_client_data("webauthn.get", opts["challenge"])
    auth_data = _make_auth_data(RP_ID, flags=0x05, sign_count=1)
    sig = _sign_assertion(priv, auth_data, client_data)

    store.verify_assertion(
        credential_id=cred_id,
        client_data_json_b64=b64url_encode(client_data),
        authenticator_data_b64=b64url_encode(auth_data),
        signature_b64=b64url_encode(sig),
        expected_rp_id=RP_ID,
        expected_origin=ORIGIN,
    )

    with pytest.raises(WebAuthnChallengeError, match="consumed"):
        store.verify_assertion(
            credential_id=cred_id,
            client_data_json_b64=b64url_encode(client_data),
            authenticator_data_b64=b64url_encode(auth_data),
            signature_b64=b64url_encode(sig),
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
        )


def test_expired_challenge_is_rejected(tmp_path: Path) -> None:
    now = [1000.0]
    store = WebAuthnStore(tmp_path / "webauthn.db", challenge_ttl_s=30.0, clock=lambda: now[0])
    priv, cred_id = _register_ephemeral(store)

    opts = store.begin_challenge(rp_id=RP_ID, origin=ORIGIN)
    now[0] += 35.0
    client_data = _make_client_data("webauthn.get", opts["challenge"])
    auth_data = _make_auth_data(RP_ID, flags=0x05, sign_count=1)
    sig = _sign_assertion(priv, auth_data, client_data)

    with pytest.raises(WebAuthnChallengeError, match="expired"):
        store.verify_assertion(
            credential_id=cred_id,
            client_data_json_b64=b64url_encode(client_data),
            authenticator_data_b64=b64url_encode(auth_data),
            signature_b64=b64url_encode(sig),
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
        )


def test_sign_count_replay_protection(tmp_path: Path) -> None:
    store = WebAuthnStore(tmp_path / "webauthn.db")
    priv, cred_id = _register_ephemeral(store)

    # First assertion with sign_count = 5 succeeds.
    opts1 = store.begin_challenge(rp_id=RP_ID, origin=ORIGIN)
    cd1 = _make_client_data("webauthn.get", opts1["challenge"])
    ad1 = _make_auth_data(RP_ID, flags=0x05, sign_count=5)
    store.verify_assertion(
        credential_id=cred_id,
        client_data_json_b64=b64url_encode(cd1),
        authenticator_data_b64=b64url_encode(ad1),
        signature_b64=b64url_encode(_sign_assertion(priv, ad1, cd1)),
        expected_rp_id=RP_ID,
        expected_origin=ORIGIN,
    )

    # Second assertion with stale sign_count = 5 (or lower) must fail with replay error.
    opts2 = store.begin_challenge(rp_id=RP_ID, origin=ORIGIN)
    cd2 = _make_client_data("webauthn.get", opts2["challenge"])
    ad2 = _make_auth_data(RP_ID, flags=0x05, sign_count=5)
    with pytest.raises(WebAuthnReplayError, match="sign_count"):
        store.verify_assertion(
            credential_id=cred_id,
            client_data_json_b64=b64url_encode(cd2),
            authenticator_data_b64=b64url_encode(ad2),
            signature_b64=b64url_encode(_sign_assertion(priv, ad2, cd2)),
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
        )


def test_rejects_bad_origin_rp_hash_and_tampered_signature(tmp_path: Path) -> None:
    store = WebAuthnStore(tmp_path / "webauthn.db")
    priv, cred_id = _register_ephemeral(store)

    # Bad origin
    opts = store.begin_challenge(rp_id=RP_ID, origin=ORIGIN)
    cd_bad_origin = _make_client_data("webauthn.get", opts["challenge"], origin="https://evil.example")
    ad = _make_auth_data(RP_ID, flags=0x05, sign_count=1)
    with pytest.raises(WebAuthnVerificationError, match="origin"):
        store.verify_assertion(
            credential_id=cred_id,
            client_data_json_b64=b64url_encode(cd_bad_origin),
            authenticator_data_b64=b64url_encode(ad),
            signature_b64=b64url_encode(_sign_assertion(priv, ad, cd_bad_origin)),
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
        )

    # Bad RP ID hash
    opts2 = store.begin_challenge(rp_id=RP_ID, origin=ORIGIN)
    cd2 = _make_client_data("webauthn.get", opts2["challenge"])
    ad_wrong_rp = _make_auth_data("wrong.example", flags=0x05, sign_count=2)
    with pytest.raises(WebAuthnVerificationError, match="RP ID"):
        store.verify_assertion(
            credential_id=cred_id,
            client_data_json_b64=b64url_encode(cd2),
            authenticator_data_b64=b64url_encode(ad_wrong_rp),
            signature_b64=b64url_encode(_sign_assertion(priv, ad_wrong_rp, cd2)),
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
        )

    # Tampered signature
    opts3 = store.begin_challenge(rp_id=RP_ID, origin=ORIGIN)
    cd3 = _make_client_data("webauthn.get", opts3["challenge"])
    ad3 = _make_auth_data(RP_ID, flags=0x05, sign_count=3)
    bad_sig = bytearray(_sign_assertion(priv, ad3, cd3, raw_p1363=True))
    bad_sig[-1] ^= 0xFF
    with pytest.raises(WebAuthnVerificationError, match="signature"):
        store.verify_assertion(
            credential_id=cred_id,
            client_data_json_b64=b64url_encode(cd3),
            authenticator_data_b64=b64url_encode(ad3),
            signature_b64=b64url_encode(bytes(bad_sig)),
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
        )


def test_webauthn_rest_lifecycle(tmp_path: Path) -> None:
    app = FastAPI()
    app.state.webauthn_store = WebAuthnStore(tmp_path / "webauthn.db")
    app.dependency_overrides[require_control_key_or_session] = lambda: None
    app.include_router(webauthn_router)

    priv = ec.generate_private_key(ec.SECP256R1())
    spki = priv.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    cred_id = b64url_encode(b"passkey-rest-1")

    with TestClient(app) as client:
        assert client.get("/api/security/webauthn/credentials").json()["count"] == 0

        reg_opts: dict[str, Any] = client.post(
            "/api/security/webauthn/register/options",
            json={"rp_id": RP_ID, "origin": ORIGIN},
        ).json()
        assert reg_opts["rp"]["id"] == RP_ID

        cd_create = _make_client_data("webauthn.create", reg_opts["challenge"])
        reg_res = client.post(
            "/api/security/webauthn/register/verify",
            json={
                "credential_id": cred_id,
                "client_data_json": b64url_encode(cd_create),
                "public_key": b64url_encode(spki),
                "label": "Laptop Touch ID",
                "rp_id": RP_ID,
                "origin": ORIGIN,
            },
        )
        assert reg_res.status_code == 201
        assert reg_res.json()["credential"]["label"] == "Laptop Touch ID"

        listed = client.get("/api/security/webauthn/credentials").json()
        assert listed["count"] == 1
        assert listed["credentials"][0]["credential_id"] == cred_id

        ch = client.post(
            "/api/security/webauthn/challenge",
            json={"action_summary": "Run shell command", "rp_id": RP_ID, "origin": ORIGIN},
        ).json()
        cd_get = _make_client_data("webauthn.get", ch["challenge"])
        ad_get = _make_auth_data(RP_ID, flags=0x05, sign_count=1)
        sig = _sign_assertion(priv, ad_get, cd_get)
        verify = client.post(
            "/api/security/webauthn/verify",
            json={
                "credential_id": cred_id,
                "client_data_json": b64url_encode(cd_get),
                "authenticator_data": b64url_encode(ad_get),
                "signature": b64url_encode(sig),
                "rp_id": RP_ID,
                "origin": ORIGIN,
            },
        )
        assert verify.status_code == 200
        assert verify.json()["verified"] is True
        assert verify.json()["sign_count"] == 1

        # Replay with stale sign_count returns 409 Conflict.
        ch2 = client.post(
            "/api/security/webauthn/challenge",
            json={"rp_id": RP_ID, "origin": ORIGIN},
        ).json()
        cd_replay = _make_client_data("webauthn.get", ch2["challenge"])
        ad_replay = _make_auth_data(RP_ID, flags=0x05, sign_count=1)
        replay = client.post(
            "/api/security/webauthn/verify",
            json={
                "credential_id": cred_id,
                "client_data_json": b64url_encode(cd_replay),
                "authenticator_data": b64url_encode(ad_replay),
                "signature": b64url_encode(_sign_assertion(priv, ad_replay, cd_replay)),
                "rp_id": RP_ID,
                "origin": ORIGIN,
            },
        )
        assert replay.status_code == 409

        deleted = client.delete(f"/api/security/webauthn/credentials/{cred_id}")
        assert deleted.status_code == 200
        assert client.delete(f"/api/security/webauthn/credentials/{cred_id}").status_code == 404
