"""A redirect off https never leads to an installed Electron runtime."""

from __future__ import annotations

import hashlib
import io
import stat
import urllib.request
import zipfile
from email.message import Message
from pathlib import Path
from urllib.response import addinfourl

import pytest

from dodaios.ui import electron_runtime as rt


def _answer(url: str, body: bytes = b"", *, code: int = 200, **headers: str) -> addinfourl:
    message = Message()
    for name, value in headers.items():
        message[name] = value
    response = addinfourl(io.BytesIO(body), message, url, code)
    response.msg = "OK"
    return response


def test_redirect_to_plain_http_is_refused_before_it_is_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = rt._electron_asset_name("linux", "x86_64")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        entry = zipfile.ZipInfo("electron")
        entry.external_attr = (stat.S_IFREG | 0o755) << 16
        archive.writestr(entry, "canary")
    blob = buffer.getvalue()
    files = {name: blob, "SHASUMS256.txt": f"{hashlib.sha256(blob).hexdigest()} *{name}\n".encode()}
    plain_http: list[str] = []

    def https_open(_self, request):
        target = request.full_url.replace("https://", "http://", 1)
        return _answer(request.full_url, code=302, Location=target)

    def http_open(_self, request):
        plain_http.append(request.full_url)
        return _answer(request.full_url, files[request.full_url.rsplit("/", 1)[-1]])

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", http_open)
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setattr(rt, "shell_source_dir", lambda: tmp_path / "no-source-shell")
    monkeypatch.setattr(rt.shutil, "which", lambda _name, **_kw: None)

    with pytest.raises(RuntimeError):
        rt.ensure_electron_runtime(
            tmp_path / "data",
            env={rt.MIRROR_ENV_VAR: "https://mirror.example.invalid/electron"},
            platform_name="linux",
            machine="x86_64",
        )
    assert plain_http == []
