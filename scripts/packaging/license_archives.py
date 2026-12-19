"""Read redistribution notices without installing or extracting registry packages."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

LEGAL = re.compile(
    r"^(?:(?:third[-_ ]?party[-_ ]?)?(?:licen[cs]es?|notices?)|copying|copyright|authors|ofl)"
    r"(?:$|[._ -])",
    re.I,
)


def download(url: str, dest: Path, integrity: str) -> None:
    if urlsplit(url).scheme != "https" or urlsplit(url).netloc not in {
        "files.pythonhosted.org",
        "registry.npmjs.org",
    }:
        raise ValueError(f"Unreviewed source: {url}")
    algorithm, expected = integrity.split("-", 1)
    if algorithm not in {"sha256", "sha512"}:
        raise ValueError(f"Unsupported integrity: {integrity}")
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
            path = Path(temp) / "download"
            with urllib.request.urlopen(url, timeout=90) as response:  # noqa: S310 - HTTPS registry allowlist above
                with path.open("wb") as stream:
                    shutil.copyfileobj(response, stream)
            path.replace(dest)
    with dest.open("rb") as stream:
        actual = hashlib.file_digest(stream, algorithm).digest()
    if actual != base64.b64decode(expected, validate=True):
        raise ValueError(f"Integrity mismatch: {url} (remove {dest} before retrying)")


def rank(item: dict) -> tuple[int, int, str]:
    name = item["filename"]
    if name.endswith("any.whl") or (
        name.endswith("win_amd64.whl") and any(t in name for t in ("cp312", "abi3", "py3-"))
    ):
        return 0, item["size"], name
    return (1 if name.endswith(".whl") else 2), item["size"], name


def pypi(cache: Path, name: str, version: str, hashes: set[str] | None) -> dict:
    key = f"{name}-{version}"
    if not re.fullmatch(r"[a-z0-9._+-]+", key):
        raise ValueError(f"Invalid registry key: {key}")
    meta = cache / f"{key}.json"
    if not meta.exists():
        with urllib.request.urlopen(
            f"https://pypi.org/pypi/{name}/{version}/json", timeout=30
        ) as r:
            meta.write_bytes(r.read())
    release = json.loads(meta.read_bytes())
    if not release["urls"] or hashes == set():
        raise ValueError(f"No matching archive for {key}")
    item = min(
        (x for x in release["urls"] if hashes is None or x["digests"]["sha256"] in hashes), key=rank
    )
    info = release["info"]
    label = info.get("license_expression") or info.get("license")
    if not label or len(label) > 200 or "\n" in label:
        label = " / ".join(
            c.split(" :: ")[-1]
            for c in info["classifiers"]
            if c.startswith("License :: ") and not c.endswith("Approved")
        )
    return {"url": item["url"], "sha256": item["digests"]["sha256"], "license": label or "UNKNOWN"}


def legal(name: str) -> bool:
    path = PurePosixPath(name)
    return bool(
        LEGAL.match(path.name)
        or any(p.lower() in {"licenses", "licences", "license", "notices"} for p in path.parts[:-1])
    ) and path.suffix.lower() not in {
        ".js",
        ".map",
        ".ts",
        ".py",
        ".pyc",
        ".so",
        ".dll",
        ".m",
        ".yml",
        ".svg",
        ".png",
        ".css",
    }


def documents(path: Path) -> dict[str, str]:
    """Never use archive entry names as local paths."""
    result = {}

    def add(name: str, body: bytes) -> None:
        try:
            text = body.decode(
                "utf-16" if body.startswith((b"\xfe\xff", b"\xff\xfe")) else "utf-8-sig"
            )
        except UnicodeDecodeError:
            text = body.decode("latin-1")
        if text.strip() and "\0" not in text:
            result[name] = text.replace("\r\n", "\n").replace("\r", "\n").strip() + "\n"

    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as wheel:
            for info in wheel.infolist():
                if legal(info.filename) and not info.is_dir():
                    if info.file_size > 16_000_000:
                        raise ValueError(f"Oversized notice: {info.filename}")
                    add(info.filename, wheel.read(info))
    else:
        with tarfile.open(path, "r|*") as archive:
            for entry in archive:
                if entry.isfile() and legal(entry.name):
                    stream = archive.extractfile(entry)
                    if stream is None or entry.size > 16_000_000:
                        raise ValueError(f"Invalid notice: {entry.name}")
                    add(entry.name, stream.read())
    return result


def collect(cache: Path, record: dict) -> dict[str, str]:
    url = record["url"]
    if "sha256" in record:
        key = record["sha256"]
        if not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("Invalid archive digest")
        integrity = "sha256-" + base64.b64encode(bytes.fromhex(key)).decode()
    else:
        key = hashlib.sha256(url.encode()).hexdigest() + ".tgz"
        integrity = record["integrity"]
    download(url, cache / key, integrity)
    return documents(cache / key)
