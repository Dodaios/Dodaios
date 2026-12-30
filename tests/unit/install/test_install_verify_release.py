"""``install-verify.sh`` run for real: what a release must hold before its installer starts."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

REPO = Path(__file__).resolve().parents[3]
VERIFIER = REPO / "install" / "install-verify.sh"
SIGNER = "https://github.com/Dodaios/Dodaios/.github/workflows/sign-installer.yml@refs/tags/"
ASKED, OLDER = "v0.6.0", "v0.5.0"
COMMITS = {ASKED: "b" * 40, OLDER: "a" * 40}

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or not (shutil.which("bash") and shutil.which("openssl")),
    reason="runs the shell verifier with stub tools on PATH",
)

# One stub for every tool the verifier calls. A "signature" is the signer's name
# and the file's digest; the certificates are real, the verifier reads them.
STUB = r"""
import base64, hashlib, json, os, re, sys
from pathlib import Path
from cryptography import x509

lab, tool, args = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
opt = {a: b for a, b in zip(args, args[1:])}
digest = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
if tool == "uname":
    print({"-s": "Linux", "-m": "x86_64"}[args[0]])
elif tool == "sha256sum":
    pins = json.loads((lab / "pins.json").read_text())
    print(pins.get(Path(args[0]).name) or digest(args[0]), args[0])
elif tool == "curl":
    url = next(a for a in args if a.startswith("https://"))
    name = url.rsplit("/", 1)[1]
    source = lab / "bin" / name.split("-linux-")[0]
    if "-linux-" not in name:
        source = lab / "releases" / url.split("/releases/download/")[1]
    if not source.is_file():
        sys.exit(22)
    Path(opt["-o"]).write_bytes(source.read_bytes())
elif tool == "cosign":
    signer = "offline"
    if "--certificate" in opt:
        cert = x509.load_pem_x509_certificate(Path(opt["--certificate"]).read_bytes())
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        signer = names.get_values_for_type(x509.UniformResourceIdentifier)[0]
        exact, pattern = opt.get("--certificate-identity"), opt.get("--certificate-identity-regexp")
        if not (signer == exact if exact else re.search(pattern, signer)):
            sys.exit("none of the expected identities matched")
    sys.exit(Path(opt["--signature"]).read_text() != f"{signer} {digest(args[-1])}")
elif tool == "slsa-verifier":
    statement = Path(opt["--provenance-path"]).read_text()
    sys.exit(statement != f"{opt['--source-tag']} {digest(args[-1])}")
elif tool == "openssl" and args[0] == "version":
    print("OpenSSL 3.5.0 8 Apr 2025")
elif tool == "openssl" and args[0] == "pkeyutl":
    sys.exit(Path(opt["-sigfile"]).read_text() != "pq " + digest(opt["-in"]))
elif tool == "openssl" and "pq-mldsa65" in opt.get("-in", ""):
    body = "".join(x for x in Path(opt["-in"]).read_text().split("\n") if "-----" not in x)
    Path(opt["-out"]).write_bytes(base64.b64decode(body))
else:
    os.execv(os.environ["REAL_OPENSSL"], ["openssl", *args])
"""


def _publish(folder: Path, tag: str) -> None:
    folder.mkdir(parents=True)
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    san = x509.SubjectAlternativeName([x509.UniformResourceIdentifier(SIGNER + tag)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([]))
        .issuer_name(x509.Name([]))
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(san, critical=True)
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
    )
    files = {
        "install.sh": 'echo "HANDOFF commit=$JARVIS_PAYLOAD_COMMIT"\n',
        "payload-commit.txt": COMMITS[tag] + "\n",
        "requirements.txt": f"# {tag}\n" + "    --hash=sha256:0\n" * 60,
    }
    for name, text in files.items():
        (folder / name).write_text(text)
        digest = hashlib.sha256(text.encode()).hexdigest()
        (folder / f"{name}.pem").write_bytes(cert)
        (folder / f"{name}.sig").write_text(f"{SIGNER}{tag} {digest}")
        (folder / f"{name}.cosign.sig").write_text(f"offline {digest}")
        (folder / f"{name}.mldsa.sig").write_text(f"pq {digest}")
        bundle = {"rekorBundle": {"Payload": {"integratedTime": 1}}}
        (folder / f"{name}.bundle").write_text(json.dumps(bundle))
    digest = hashlib.sha256(files["install.sh"].encode()).hexdigest()
    (folder / "personal-jarvis.intoto.jsonl").write_text(f"{tag} {digest}")
    for source in ("keys/offline-ceremony.pub", "keys/pq-mldsa65.pub.pem"):
        shutil.copy(REPO / "install" / source, folder)
    shutil.copy(REPO / "install" / "in-toto" / "layout-content-anchor.json", folder)


@pytest.fixture
def lab(tmp_path: Path) -> Path:
    for tag in (ASKED, OLDER):
        _publish(tmp_path / "releases" / tag, tag)
    text = VERIFIER.read_text(encoding="utf-8")
    pins = {
        tool: re.search(rf'^readonly {name}_SHA256_LINUX_AMD64="(\w+)"', text, re.M).group(1)
        for tool, name in (("cosign", "COSIGN"), ("slsa-verifier", "SLSA_VERIFIER"))
    }
    (tmp_path / "pins.json").write_text(json.dumps(pins))
    (tmp_path / "stub.py").write_text(STUB)
    (tmp_path / "bin").mkdir()
    for tool in ("uname", "sha256sum", "curl", "cosign", "slsa-verifier", "openssl"):
        stub = tmp_path / "bin" / tool
        stub.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{tmp_path}/stub.py" "{tmp_path}" {tool} "$@"\n'
        )
        stub.chmod(0o755)
    return tmp_path


def _run(lab: Path) -> tuple[bool, str]:
    env = {
        "PATH": f"{lab / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "REAL_OPENSSL": shutil.which("openssl") or "",
        "HOME": str(lab),
        "TMPDIR": str(lab),
        "JARVIS_INSTALL_TAG": ASKED,
        "NO_COLOR": "1",
    }
    done = subprocess.run(
        ["bash", str(VERIFIER)], env=env, capture_output=True, text=True, timeout=120, check=False
    )
    return "HANDOFF" in done.stdout, done.stdout + done.stderr


def test_a_complete_release_is_handed_to_its_installer(lab: Path) -> None:
    started, output = _run(lab)
    assert started and f"commit={COMMITS[ASKED]}" in output, output


@pytest.mark.parametrize("name", ["payload-commit.txt", "requirements.txt"])
def test_a_file_signed_for_another_release_is_refused(lab: Path, name: str) -> None:
    for genuine in (lab / "releases" / OLDER).glob(f"{name}*"):
        shutil.copy(genuine, lab / "releases" / ASKED)
    started, output = _run(lab)
    assert not started, f"{ASKED} was requested, {name} of {OLDER} was accepted:\n{output}"


@pytest.mark.parametrize("name", ["install.sh", "payload-commit.txt", "requirements.txt"])
def test_a_missing_post_quantum_signature_is_refused_on_openssl_3_5(lab: Path, name: str) -> None:
    (lab / "releases" / ASKED / f"{name}.mldsa.sig").unlink()
    started, output = _run(lab)
    assert not started, f"{name} was accepted without its ML-DSA signature:\n{output}"
