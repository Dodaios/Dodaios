"""Guards around the pip-audit step in .github/workflows/sign-installer.yml."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "sign-installer.yml"
REQUIREMENTS_PATH = REPO_ROOT / "requirements.txt"


def _pip_audit_script() -> str:
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["pip-audit"]["steps"]
    for step in steps:
        run = str(step.get("run") or "")
        if "pip-audit -r requirements.txt" in run:
            return run
    raise AssertionError("pip-audit command not found in sign-installer.yml")


def test_pip_audit_stays_strict_and_fail_closed() -> None:
    script = _pip_audit_script()
    assert "--strict" in script
    assert "--disable-pip" in script
    assert "pip-audit -r requirements.txt" in script


def test_pillow_cve_ignore_is_self_expiring_and_matches_lockfile() -> None:
    script = _pip_audit_script()
    reqs = REQUIREMENTS_PATH.read_text(encoding="utf-8")
    has_ignore = "--ignore-vuln CVE-2026-137940" in script
    pins_13_0_0 = bool(re.search(r"^pillow==13\.0\.0(\b| )", reqs, re.MULTILINE))
    if has_ignore:
        assert pins_13_0_0, (
            "requirements.txt no longer pins pillow==13.0.0; "
            "remove --ignore-vuln CVE-2026-137940 from sign-installer.yml"
        )
        assert "ImageMath" in script
