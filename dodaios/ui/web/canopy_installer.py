"""Hand a locally chosen Canopy package to the OS for interactive review."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from xml.etree import ElementTree

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

_PICKER = """try
    return POSIX path of (choose file of type {"pkg"} with prompt "Canopy.pkg")
on error number -128
    return ""
end try"""
_LOCK = threading.Lock()


def _run(*args: str, picker: bool = False) -> str:
    result = subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        timeout=180 if picker else 15,
        check=False,
    )
    if picker and args[0] == "/usr/bin/zenity" and result.returncode == 1:
        return ""
    result.check_returncode()
    return result.stdout.removesuffix("\n")


def _check_mac_package(path: str) -> None:
    # Identity is a mix-up check. Installer remains responsible for trust and consent.
    from dodaios.documents.document_text import safe_xml_parser

    raw = _run("/usr/bin/tar", "-xOf", path, "PackageInfo")
    if len(raw) > 262144 or "<!DOCTYPE" in raw or "<!ENTITY" in raw:
        raise ValueError("Invalid package metadata")
    try:
        parser = safe_xml_parser()
        parser.feed(raw)
        info = parser.close()
    except ElementTree.ParseError as exc:
        raise ValueError("Invalid package metadata") from exc
    if (
        info.tag != "pkg-info"
        or info.get("identifier") != "com.dodaios.canopy.station"
        or info.get("install-location") != "/Library/Dodaios/Canopy"
    ):
        raise ValueError("Unexpected Canopy package")


def open_installer(platform: str) -> bool:
    """No client-supplied paths, unattended installs or privilege escalation."""
    if platform not in {"darwin", "linux"} or not _LOCK.acquire(blocking=False):
        raise ValueError("Installer unavailable")
    try:
        mac = platform == "darwin"
        selected = (
            _run("/usr/bin/osascript", "-e", _PICKER, picker=True)
            if mac
            else _run("/usr/bin/zenity", "--file-selection", "--file-filter=*.deb", picker=True)
        )
        if not selected:
            return False
        path = Path(selected)
        if (
            not path.is_absolute()
            or path.suffix.lower() != (".pkg" if mac else ".deb")
            or path.is_symlink()
            or not path.is_file()
        ):
            raise ValueError("Invalid package selection")
        if mac:
            _check_mac_package(selected)
            _run("/usr/bin/open", "-b", "com.apple.installer", selected)
        else:
            if path.stat().st_mode & 0o111 or _run(
                "/usr/bin/dpkg-deb", "--field", selected, "Package"
            ) != "dodaios-canopy":
                raise ValueError("Unexpected Canopy package")
            _run("/usr/bin/xdg-open", selected)
        return True
    finally:
        _LOCK.release()
