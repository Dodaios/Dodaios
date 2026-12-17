"""Publish a static model, image or local HTML review to the running studio."""

import argparse
import hashlib
import os
from pathlib import Path
import secrets
import shutil


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument(
        "--base",
        type=Path,
        default=Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share"))
        / "Dodaios"
        / "Canopy",
    )
    args = parser.parse_args()
    source = args.source
    cap = (
        1024 * 1024 if source.suffix.lower() in {".html", ".htm"} else 64 * 1024 * 1024
    )
    pictures = {".png", ".jpg", ".jpeg", ".webp"}
    if source.suffix.lower() in pictures:
        cap = 24 * 1024 * 1024
    if (
        source.suffix.lower()
        not in {".obj", ".glb", ".stl", ".htm", ".html", *pictures}
        or not source.is_file()
        or source.is_symlink()
        or not 0 < source.stat().st_size <= cap
    ):
        parser.error(
            "Choose a local GLB, STL or OBJ up to 64 MiB, a PNG/JPEG/WebP up to 24 MiB or HTML up to 1 MiB"
        )
    tray = args.base / "Incoming"
    if not tray.is_dir() or tray.is_symlink():
        parser.error("Install and open the local station first")
    key = secrets.token_hex(8)
    target = tray / (key + source.suffix.lower())
    draft = tray / (key + ".partial")
    with source.open("rb") as src, draft.open("xb") as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)
    if os.name == "nt":
        draft.rename(target)
    else:
        os.link(draft, target)
        draft.unlink()
    with target.open("rb") as ready:
        digest = hashlib.file_digest(ready, "sha256").hexdigest()
    print(f"CANOPY_EXPORT {target.name} {digest}")
    print("Delivered to the studio import tray.")


if __name__ == "__main__":
    main()
