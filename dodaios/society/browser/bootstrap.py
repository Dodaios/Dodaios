"""Verified per-user Python bootstrap for frozen desktop installations."""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

UV_VERSION = "0.12.9"
#: SHA-256 of that version's wheels, shipped with the app: a hash that comes
#: with the download proves nothing. Renew them together with ``UV_VERSION``
#: (``https://pypi.org/pypi/uv/<version>/json``, ``urls[].digests.sha256``).
UV_WHEELS = {
    "win_amd64": "871e884c3329f69c12bb7426edb9e727745c3bb2db6d9e0538ce0e1bdfb64916",
    "win_arm64": "31fddf25d756a51fe33f7831ff697a122628dd3121c37c435c39c678428f937b",
    "macosx_x86_64": "0cb7e8a732d81f25d364de8d6ac69f4d00d56b581918ac242eeaeffb53977588",
    "macosx_arm64": "0af988f800778913d36f9bf6905eb21c917dccc403bb364ad739bfd383acf491",
    "manylinux_x86_64": "5badfd805fd88bf99b4b4f044f6e8f762f1892cab27477f4427bb473e93dd049",
    "manylinux_aarch64": "cce6e716df290b7f4a31f76ef39866e1dc006e947520a660459dea00b5d55234",
}


def ensure_uv(root: Path, *, prefer_path: bool = True) -> str:
    """A verified ``uv`` binary: from PATH, else downloaded once into ``root``.

    ``prefer_path=False`` skips PATH and uses the pinned :data:`UV_VERSION`, for
    callers that rely on flags an older user-installed uv may lack.
    """
    found = shutil.which("uv") if prefer_path else None
    if found:
        return found
    target = root / ("uv.exe" if os.name == "nt" else "uv")
    if target.is_file():
        return str(target)
    machine = platform.machine().lower()
    arm = machine in {"arm64", "aarch64"}
    if os.name == "nt":
        wanted = "win_arm64" if arm else "win_amd64"
    elif sys.platform == "darwin":
        wanted = "macosx_arm64" if arm else "macosx_x86_64"
    else:
        wanted = "manylinux_aarch64" if arm else "manylinux_x86_64"
    expected = UV_WHEELS[wanted]
    with urllib.request.urlopen(f"https://pypi.org/pypi/uv/{UV_VERSION}/json", timeout=30) as res:
        metadata = json.load(res)
    wheel = next((x for x in metadata["urls"] if x["digests"]["sha256"] == expected), None)
    if wheel is None:
        raise RuntimeError("The Python bootstrap binary is not the one Dodaios was built with")
    if (
        urlsplit(wheel["url"]).scheme != "https"
        or urlsplit(wheel["url"]).hostname != "files.pythonhosted.org"
    ):
        raise RuntimeError("Unexpected Python bootstrap download host")
    with urllib.request.urlopen(wheel["url"], timeout=120) as res:  # noqa: S310 — HTTPS host checked
        blob = res.read(100_000_000)
    if hashlib.sha256(blob).hexdigest() != expected:
        raise RuntimeError("Python bootstrap checksum mismatch")
    root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        member = next(n for n in archive.namelist() if n.endswith("/" + target.name))
        temporary = target.with_suffix(".tmp")
        temporary.write_bytes(archive.read(member))
        temporary.chmod(0o755)
        os.replace(temporary, target)
        for name in archive.namelist():
            if "license" in name.lower() and not name.endswith("/"):
                (root / ("uv-" + Path(name).name)).write_bytes(archive.read(name))
    return str(target)
