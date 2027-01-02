"""The desktop certificate a paired phone pins (BL-010 T15).

A self-signed certificate for the local HTTPS origin of the native companion.
The phone does not trust it through a certificate authority: the pairing QR
code carries its SHA-256 fingerprint, and the phone refuses any other. The
private key lives in the credential store, never in the data folder; the
certificate itself is public. A missing key makes a new pair, so old phones
must pair again.

Created on first use by the owner, never at boot.
"""

from __future__ import annotations

import datetime
import hashlib
import logging
import os
import ssl
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

if TYPE_CHECKING:
    from dodaios.society.credentials import SecretStore

log = logging.getLogger("dodaios.mobile.native_tls")

KEY_SLOT = "nelson-native-tls-key"
CERT_NAME = "native-tls.crt"
VALID_DAYS = 825


@dataclass(frozen=True, slots=True)
class Identity:
    certificate_pem: bytes
    sha256: str


def _fingerprint(certificate: x509.Certificate) -> str:
    return hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest()


def _matching(certificate: x509.Certificate, key_pem: str) -> bool:
    try:
        key = serialization.load_pem_private_key(key_pem.encode(), password=None)
    except (ValueError, TypeError) as exc:
        log.warning("The native TLS key is unreadable (%s); making a new one.", type(exc).__name__)
        return False
    spki = serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    return key.public_key().public_bytes(*spki) == certificate.public_key().public_bytes(*spki)


def _create(now: datetime.datetime) -> tuple[x509.Certificate, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Dodaios local companion")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return certificate, key_pem


def load_or_create(directory: Path, secrets: SecretStore) -> Identity:
    """The current identity; a new one when the pair is missing, mismatched or expiring."""
    path = directory / CERT_NAME
    now = datetime.datetime.now(datetime.UTC)
    key_pem = secrets.get(KEY_SLOT)
    try:
        certificate = x509.load_pem_x509_certificate(path.read_bytes())
    except FileNotFoundError:  # no certificate yet is the first-run state; one is made below
        certificate = None
    except ValueError as exc:
        log.warning("The native TLS certificate is unreadable (%s); making a new one.", exc)
        certificate = None
    if (
        certificate is not None
        and key_pem
        and certificate.not_valid_after_utc - now > datetime.timedelta(days=30)
        and _matching(certificate, key_pem)
    ):
        return Identity(path.read_bytes(), _fingerprint(certificate))
    certificate, key_pem = _create(now)
    if not secrets.set(KEY_SLOT, key_pem):
        raise RuntimeError("The credential store refused the companion's TLS key.")
    directory.mkdir(parents=True, exist_ok=True)
    pem = certificate.public_bytes(serialization.Encoding.PEM)
    path.write_bytes(pem)
    fingerprint = _fingerprint(certificate)
    log.info(
        "New native companion certificate %s…; paired phones must pair again.", fingerprint[:12]
    )
    return Identity(pem, fingerprint)


def server_context(directory: Path, secrets: SecretStore) -> tuple[ssl.SSLContext, str]:
    """A TLS server context for the native listener, and the fingerprint phones pin.

    ``ssl`` loads a key only from a file, so the key passes through a private
    temporary folder that is gone before this returns.
    """
    identity = load_or_create(directory, secrets)
    key_pem = secrets.get(KEY_SLOT)
    if not key_pem:
        raise RuntimeError("The companion's TLS key is not in the credential store.")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory(prefix="dodaios-native-tls-") as private:
        cert_path = Path(private) / "cert.pem"
        key_path = Path(private) / "key.pem"
        cert_path.write_bytes(identity.certificate_pem)
        descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(key_pem)
        context.load_cert_chain(cert_path, key_path)
    return context, identity.sha256


__all__ = ["CERT_NAME", "KEY_SLOT", "Identity", "load_or_create", "server_context"]
