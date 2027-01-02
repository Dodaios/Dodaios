"""The native companion's LAN HTTPS listener: opt-in, private address, pinned TLS."""

from __future__ import annotations

import asyncio
import hashlib
import ssl
import tempfile
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from dodaios.mobile import native_tls
from dodaios.ui.web import native_listener
from tests.fakes.fake_secret_store import FakeSecretStore


@pytest.fixture(autouse=True)
def _no_listener(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(native_listener, "_LISTENER", None)
    yield


def _context(tmp_path: Path) -> tuple[ssl.SSLContext, str]:
    return native_tls.server_context(tmp_path, FakeSecretStore())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "hosts",
    [[], ["127.0.0.1"], ["8.8.8.8"], ["0.0.0.0"], ["169.254.1.2"], ["fd00::1"], ["host.lan"]],  # noqa: S104
)
async def test_only_a_private_lan_address_is_ever_bound(tmp_path: Path, hosts: list[str]) -> None:
    contexts: list[int] = []

    def context() -> tuple[ssl.SSLContext, str]:
        contexts.append(1)
        return _context(tmp_path)

    with pytest.raises(LookupError):
        await native_listener.enable(lambda: hosts, context)

    assert native_listener.current() is None
    assert contexts == []


def test_the_tls_key_leaves_no_file_behind(tmp_path: Path) -> None:
    before = set(Path(tempfile.gettempdir()).glob("dodaios-native-tls-*"))

    context, sha256 = _context(tmp_path)

    assert isinstance(context, ssl.SSLContext) and len(sha256) == 64
    assert set(Path(tempfile.gettempdir()).glob("dodaios-native-tls-*")) == before
    assert not any("KEY" in p.read_text(errors="ignore") for p in tmp_path.iterdir())


@pytest.mark.asyncio
async def test_it_serves_only_phone_routes_with_the_pinned_certificate(tmp_path: Path) -> None:
    # Loopback here, so the test never opens a LAN port (or a firewall prompt);
    # ``enable`` is what keeps production on a LAN address.
    context, sha256 = _context(tmp_path)
    listener = await native_listener.NativeListener.start("127.0.0.1", context, sha256, port=0)
    try:
        host, port = listener.origin.removeprefix("https://").rsplit(":", 1)
        client_tls = ssl.create_default_context()
        client_tls.check_hostname = False
        client_tls.verify_mode = ssl.CERT_NONE
        async with httpx.AsyncClient(base_url=listener.origin, verify=client_tls) as client:
            assert (await client.get("/api/nelson/native/devices")).status_code in {404, 405}
            refused = await client.post("/api/nelson/native/pair/redeem", json={})
            assert refused.status_code == 400  # the contract's invalid-input answer
        served = x509.load_pem_x509_certificate(
            (await asyncio.to_thread(ssl.get_server_certificate, (host, int(port)))).encode()
        )
    finally:
        await listener.aclose()

    with pytest.raises(OSError):
        await asyncio.to_thread(ssl.get_server_certificate, (host, int(port)), timeout=2)
    pinned = hashlib.sha256(served.public_bytes(serialization.Encoding.DER)).hexdigest()
    if pinned != listener.sha256 and served.issuer != served.subject:
        # A TLS-inspecting antivirus re-signed the loopback connection: exactly
        # what the phone's pin refuses, but it hides the listener's own certificate.
        pytest.skip(
            f"local TLS inspection re-signs loopback TLS ({served.issuer.rfc4514_string()})"
        )
    assert pinned == listener.sha256
