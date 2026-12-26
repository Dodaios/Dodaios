"""Record generated release files separately from reviewed source and dependency inputs."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

DIST = "dodaios/ui/web/dist/"
MANIFEST = DIST + "BUNDLE_SHA256.json"
NOTICE = "THIRD_PARTY_NOTICES.txt"
HEADING = "Bundled production packages (including web workers and font assets)"
SEPARATOR = "\n\n" + "-" * 70 + "\n\n"


def _hashes(root: Path, paths: list[str]) -> dict[str, str]:
    files = [p for p in paths if p.startswith(DIST) and p != MANIFEST]
    if DIST + "index.html" not in files or DIST + NOTICE not in files:
        raise ValueError("Release bundle is missing the entry point or third-party notices.")
    hashes = {}
    for path in files:
        item = root / path
        if item.is_symlink() or not item.is_file():
            raise ValueError(f"Expected a regular release file: {path}")
        hashes[path.removeprefix(DIST)] = hashlib.sha256(item.read_bytes()).hexdigest()
    return hashes


def write(root: Path, paths: list[str]) -> None:
    """Snapshot exactly the bundle files staged after orphan pruning."""
    hashes = _hashes(root, paths)
    target = root / MANIFEST
    if target.is_symlink():
        raise ValueError("The bundle manifest must be a regular file.")
    target.write_bytes((json.dumps(hashes, sort_keys=True, indent=2) + "\n").encode())


def verify(root: Path, paths: list[str], packages: dict) -> None:
    """Verify every tracked output and bind the generated notices to reviewed packages."""
    if not any(path.startswith(DIST) for path in paths):
        return  # The source branch does not track the generated web bundle.
    manifest = root / MANIFEST
    if MANIFEST not in paths or manifest.is_symlink() or not manifest.is_file():
        raise ValueError("Release bundle is missing its tracked digest manifest.")
    hashes = _hashes(root, paths)
    if json.loads(manifest.read_text("utf8")) != hashes:
        raise ValueError("Release bundle file set or digest changed.")
    copied = (root / "dodaios/ui/web/frontend/public" / NOTICE).read_text("utf8").strip()
    notice = (root / DIST / NOTICE).read_text("utf8")
    prefix = SEPARATOR.join((copied, HEADING, ""))
    if not copied or not notice.startswith(prefix):
        raise ValueError("Missing or altered frontend attribution.")
    for entry in notice[len(prefix):].split(SEPARATOR):
        name, _, terms = entry.partition("\n\n")
        if not terms.strip() or "npm:" + name not in packages:
            raise ValueError(f"Missing terms or unreviewed frontend package: {name}")


if __name__ == "__main__":
    from scripts.packaging.license_inventory import tracked

    repo = Path(__file__).resolve().parents[2]
    write(repo, tracked(repo))
