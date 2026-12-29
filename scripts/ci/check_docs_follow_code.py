#!/usr/bin/env python3
"""Fail a pull request that changes a feature and leaves its documentation behind.

``check_public_docs.py`` checks the form of the user guide, not whether it still
describes the app. This gate compares the commits since the merge base:

1. A page of the user guide must change together with the files it describes
   (``authoritative_sources`` in ``docs/authoring/public-docs-manifest.yaml``).
2. A ``feat`` commit must come with a change to a hand-written page under
   ``docs/``. That catches a new feature no page describes yet. Decision records,
   README translations and generated references do not count.

When the documentation really stays true, say why on one line of a commit message::

    Docs-Unaffected: the retry is internal, the page describes the same steps

Usage: ``python scripts/ci/check_docs_follow_code.py --base origin/main``.
Exit codes: 0 = passed, 1 = findings, 2 = the comparison could not run.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

MANIFEST = "docs/authoring/public-docs-manifest.yaml"
NOT_A_FEATURE_PAGE = ("docs/adr/", "docs/i18n/")
_FEAT_RE = re.compile(r"feat(\([^)]*\))?!?:", re.IGNORECASE)
_UNAFFECTED_RE = re.compile(r"^Docs-Unaffected:[ \t]*(\S.{9,})$", re.IGNORECASE | re.MULTILINE)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed git executable with explicit args
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    ).stdout


def _touches(source: str, changed: set[str]) -> bool:
    folder = source.rstrip("/") + "/"
    return source in changed or any(path.startswith(folder) for path in changed)


def find_stale(changed: set[str], messages: list[str], manifest: dict) -> list[str]:
    """Return one line per page or feature the change leaves undocumented."""
    if any(_UNAFFECTED_RE.search(message) for message in messages):
        return []
    findings = []
    for page in manifest["pages"]:
        sources = [s for s in page["authoritative_sources"] if _touches(s, changed)]
        if sources and page["file"] not in changed:
            findings.append(f"{page['file']}: not updated, but it describes {', '.join(sources)}")

    generated = manifest["generated_reference_policy"]["paths"]
    documented = any(
        path.startswith("docs/")
        and path.endswith(".md")
        and not path.startswith(NOT_A_FEATURE_PAGE)
        and path not in generated
        for path in changed
    )
    if not documented:
        subjects = [message.strip().split("\n", 1)[0] for message in messages]
        findings += [f"no page under docs/ covers: {s}" for s in subjects if _FEAT_RE.match(s)]
    return findings


def check_repo(repo: Path, base: str) -> list[str]:
    fork = _git(repo, "merge-base", base, "HEAD").strip()
    # --no-renames lists a moved file under its old path too, the one a page names.
    diff = _git(repo, "diff", "--name-only", "--no-renames", "-z", fork, "HEAD")
    log = _git(repo, "log", "--no-merges", "-z", "--format=%B", f"{fork}..HEAD")
    manifest = yaml.safe_load((repo / MANIFEST).read_text(encoding="utf-8"))
    return find_stale(set(filter(None, diff.split("\0"))), log.split("\0"), manifest)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="Git ref the change is compared with.")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    try:
        findings = check_repo(args.repo, args.base)
    except subprocess.CalledProcessError as exc:
        print(f"check_docs_follow_code: cannot compare with {args.base}: {exc.stderr.strip()}")
        return 2
    if not findings:
        print("check_docs_follow_code: OK")
        return 0
    print("check_docs_follow_code: FAILED - the documentation did not follow the change:\n")
    for finding in findings:
        print(f"  - {finding}")
    print(
        "\nRead each page: add what is new, correct what changed, delete what is gone. If it is"
        "\nstill true, add one line with the reason to a commit message:"
        "\n\n    Docs-Unaffected: <why the documentation stays true>"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
