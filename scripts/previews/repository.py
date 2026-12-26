"""Pin every review decision to an open, trusted PR on the current origin."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts import dev_preview
from scripts.ci import pr_checks


def command(root: Path, *args: str, timeout: int = 120) -> str:
    result = subprocess.run(
        list(args),
        cwd=root,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"{args[0]} {args[1]} failed ({result.returncode})")
    return result.stdout.strip()


def check_identity(facts: dict, slug: str, head: str) -> None:
    if (
        not re.fullmatch("[a-f0-9]{40}", head)
        or facts.get("state") != "open"
        or facts.get("base", {}).get("ref") != "main"
        or (facts.get("head", {}).get("repo") or {}).get("full_name", "").lower() != slug.lower()
        or facts["head"]["sha"] != head
        or facts.get("author_association") not in dev_preview.TRUSTED_ASSOCIATIONS
        or facts["head"]["ref"].startswith("gh-readonly-queue/")
    ):
        raise ValueError("untrusted")


class Repository:
    def __init__(self, path: Path):
        self.path = path
        self.slug = dev_preview.origin_slug(path)
        if not self.slug:
            raise ValueError("origin")

    def read(self, args: list[str]) -> object:
        return json.loads(command(self.path, "gh", *args))

    def facts(self, number: int, head: str = "") -> dict:
        if type(number) is not int or not 1 <= number <= 2147483647:
            raise ValueError("number")
        facts = self.read(["api", f"repos/{self.slug}/pulls/{number}"])
        if not isinstance(facts, dict):
            raise ValueError("missing")
        head = head or facts["head"]["sha"]
        check_identity(facts, self.slug, head)
        ref = "refs/heads/" + facts["head"]["ref"]
        if command(self.path, "git", "ls-remote", "--heads", "origin", ref) != head + "\t" + ref:
            raise ValueError("changed")
        return facts

    def ui_change(self, number: int) -> bool:
        from scripts.previews.screens import needs_images

        paths = command(
            self.path,
            "gh",
            "api",
            "--paginate",
            f"repos/{self.slug}/pulls/{int(number)}/files?per_page=100",
            "--jq",
            ".[] | .filename, .previous_filename // empty",
        )
        return needs_images(paths.splitlines())

    def verify(self, number: int, head: str) -> dict:
        facts = self.facts(number, head)
        result = pr_checks.inspect_pr(
            self.read, self.slug, number, head, required=["CI gate", "CodeQL"]
        )
        if result.state != "green":
            raise ValueError("checks")
        return facts

    def materialize(self, items: list[dict]) -> str:
        """A combined preview is a synthetic, unreferenced commit. Never push it."""
        heads = []
        for item in items:
            number, head = item["number"], item["head"]
            self.facts(number, head)
            ref = f"refs/dodaios/previews/{number}/{head}"
            command(
                self.path, "git", "fetch", "--quiet", "origin", f"refs/pull/{number}/head:{ref}"
            )
            if command(self.path, "git", "rev-parse", ref) != head:
                raise ValueError("changed")
            heads.append(head)
        if len(heads) == 1:
            return heads[0]
        command(self.path, "git", "fetch", "--quiet", "origin", "main")
        tip = command(self.path, "git", "rev-parse", "origin/main")
        for head in heads:
            try:
                tree = command(self.path, "git", "merge-tree", "--write-tree", tip, head)
            except RuntimeError as err:
                raise ValueError("conflict") from err
            tip = command(
                self.path,
                "git",
                "commit-tree",
                tree.splitlines()[0],
                "-p",
                tip,
                "-p",
                head,
                "-m",
                "Local combined preview",
            )
        return tip
