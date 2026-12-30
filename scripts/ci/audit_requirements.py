#!/usr/bin/env python3
"""Audit ``requirements.txt`` for known vulnerabilities; a finding blocks a release.

``release-cut.yml`` runs this before it computes a version, ``sign-installer.yml``
again on the tag. It wraps ``pip-audit --strict``, so an advisory lookup that
fails also fails the audit. A finding passes only while all of this holds:

1. ``osv-scanner.toml`` beside the lock accepts the advisory with a reason, and
   its ``ignoreUntil`` date has not passed;
2. the advisory lists no fixed release: once there is one, the lock has to move
   (``bump_locked_package.py``);
3. the code named in ``MUST_STAY_UNUSED`` is still unused in the product.
"""

from __future__ import annotations

import datetime
import json
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

LOCK = "requirements.txt"
EXCEPTIONS = "osv-scanner.toml"
PRODUCT = ("dodaios", "install", "packaging", "sdk")
#: Accepted because nothing calls the vulnerable code: advisory -> its name.
MUST_STAY_UNUSED = {"CVE-2026-137940": "ImageMath"}


def accepted_until(root: Path = ROOT) -> dict[str, datetime.date]:
    """Advisory id -> last day its written exception counts."""
    path = root / EXCEPTIONS
    if not path.is_file():
        return {}
    entries = tomllib.loads(path.read_text(encoding="utf-8")).get("IgnoredVulns", [])
    return {entry["id"]: entry["ignoreUntil"] for entry in entries}


def users_of(name: str, root: Path = ROOT) -> list[str]:
    """Tracked Python files of the product that name ``name``."""
    found = subprocess.run(
        ["git", "grep", "-lw", name, "--", *(f"{folder}/*.py" for folder in PRODUCT)],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    if found.returncode not in (0, 1):  # 1 = no match
        raise RuntimeError(f"git grep failed: {found.stderr.strip()}")
    return found.stdout.splitlines()


def judge(
    report: dict[str, Any], accepted: dict[str, datetime.date], today: datetime.date
) -> tuple[list[str], list[str]]:
    """Split the findings of a pip-audit report into (blocking, accepted)."""
    blocking, passed = [], []
    for package in report["dependencies"]:
        for vuln in package.get("vulns", []):
            ids = {vuln["id"], *vuln["aliases"]}
            label = f"{package['name']} {package['version']} {vuln['id']}"
            until = max((accepted[i] for i in ids if i in accepted), default=None)
            users = [f for i in ids if i in MUST_STAY_UNUSED for f in users_of(MUST_STAY_UNUSED[i])]
            if vuln["fix_versions"]:
                blocking.append(f"{label}: fixed in {', '.join(vuln['fix_versions'])}, update")
            elif until is None:
                blocking.append(f"{label}: no fixed release and no exception in {EXCEPTIONS}")
            elif today > until:
                blocking.append(f"{label}: its exception ended on {until}, review it again")
            elif users:
                blocking.append(f"{label}: accepted as unused, but used in {', '.join(users)}")
            else:
                passed.append(f"{label}: no fixed release, accepted until {until}")
    return blocking, passed


def main() -> int:
    audit = subprocess.run(
        ["pip-audit", "-r", LOCK, "--strict", "--disable-pip", "--progress-spinner=off"]
        + ["--format=json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    try:
        report = json.loads(audit.stdout)
    except ValueError:
        report = {}
    # pip-audit exits 1 for findings and for its own errors alike. Only a
    # complete report with findings may be judged; anything else is a failure.
    found = any(package.get("vulns") for package in report.get("dependencies", []))
    if not report.get("dependencies") or bool(audit.returncode) != found:
        print(f"::error::pip-audit did not finish: {audit.stderr.strip()}")
        return 1
    blocking, passed = judge(report, accepted_until(), datetime.datetime.now(datetime.UTC).date())
    for line in passed:
        print(f"::notice::{line} ({EXCEPTIONS})")
    for line in blocking:
        print(f"::error::{line}")
    print(f"{LOCK}: {len(blocking)} blocking, {len(passed)} accepted")
    return bool(blocking)


if __name__ == "__main__":
    sys.exit(main())
