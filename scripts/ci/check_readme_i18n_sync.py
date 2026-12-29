#!/usr/bin/env python3
"""Fail-closed CI gate: every README update keeps all docs/i18n/ translations in sync.

Checks two classes of invariants across ``README.md`` and ``docs/i18n/README.*.md``:

1. **Whole-tree parity (always enforced):**
   - No repo-relative URLs in ``README.md`` or any translation (reuses
     ``check_readme_absolute_urls.find_relative_urls``).
   - Every ``docs/i18n/README.*.md`` file on disk is linked from ``README.md``,
     and every ``docs/i18n/README.*.md`` linked from ``README.md`` exists on disk.
   - Every translation has the exact same set of external URLs as ``README.md``
     (with its own file URL swapped for ``README.md``) and never links to itself.
   - Every translation has the exact same fenced code blocks, ``## `` section
     count, and byte-identical ``<!-- contributors:start/end -->`` block as
     ``README.md``.
   - Every in-page ``#anchor`` link in ``README.md`` and each translation
     resolves to a heading slug in the same file.

2. **Diff freshness (when ``--base <ref>`` is supplied):**
   - If ``README.md`` changed outside the contributors block since the merge
     base with ``<ref>``, every ``docs/i18n/README.*.md`` must also be updated
     outside the contributors block in the same change.

Cross-platform, stdlib-only. Exit codes: 0 = passed, 1 = findings, 2 = usage error.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402
from scripts.ci.check_readme_absolute_urls import find_relative_urls  # noqa: E402

BLOB_PREFIX = "https://github.com/Dodaios/Dodaios/blob/main/"
CONTRIB_START = "<!-- contributors:start -->"
CONTRIB_END = "<!-- contributors:end -->"

_HTML_URL_RE = re.compile(r'\b(?:src|href|srcset)=(["\'])(https?://[^"\']+)\1')
_MARKDOWN_URL_RE = re.compile(r"!?\[[^\]]*\]\((https?://[^)\s]+)\)")
_I18N_LINK_RE = re.compile(r"https://github\.com/Dodaios/Dodaios/blob/main/(docs/i18n/README\.[^)\s\"']+\.md)")
_HTML_ANCHOR_RE = re.compile(r'\bhref=(["\'])#([^"\']+)\1')
_MARKDOWN_ANCHOR_RE = re.compile(r"(?<!!)\[[^\]]*\]\(#([^)\s]+)\)")
_FENCE_OPEN_RE = re.compile(r"^(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)(?:\s+#+)?\s*$")


def _extract_external_urls(text: str) -> set[str]:
    urls = {match.group(2) for match in _HTML_URL_RE.finditer(text)}
    urls.update(_MARKDOWN_URL_RE.findall(text))
    return urls


def _split_fenced_blocks(text: str) -> tuple[list[str], list[str]]:
    """Return ``(fenced_blocks, non_code_lines)`` from Markdown ``text``."""
    blocks: list[str] = []
    prose_lines: list[str] = []
    opener: str | None = None
    current_block: list[str] = []

    for line in text.splitlines():
        if opener is None:
            match = _FENCE_OPEN_RE.match(line)
            if match:
                opener = match.group(1)
                current_block = [line]
            else:
                prose_lines.append(line)
            continue

        current_block.append(line)
        if re.fullmatch(rf"{re.escape(opener[0])}{{{len(opener)},}}\s*", line):
            blocks.append("\n".join(current_block))
            opener = None
            current_block = []

    if opener is not None:
        blocks.append("\n".join(current_block))
    return blocks, prose_lines


def _github_slug(heading: str) -> str:
    """Compute GitHub's GFM heading anchor slug (preserving Unicode letters/marks)."""
    out: list[str] = []
    for ch in heading.strip().lower():
        cat = unicodedata.category(ch)
        if ch == " ":
            out.append("-")
        elif ch == "-" or cat[0] in ("L", "M", "N"):
            out.append(ch)
    return "".join(out)


def _heading_slugs_and_h2(prose_lines: list[str]) -> tuple[set[str], list[str]]:
    slugs: set[str] = set()
    counts: dict[str, int] = {}
    h2s: list[str] = []
    for line in prose_lines:
        match = _HEADING_RE.match(line)
        if not match:
            continue
        level = len(match.group(1))
        title = match.group(2).strip()
        if level == 2:
            h2s.append(title)
        base = _github_slug(title)
        seen = counts.get(base, 0)
        counts[base] = seen + 1
        slugs.add(base if seen == 0 else f"{base}-{seen}")
    return slugs, h2s


def _extract_in_page_anchors(prose_lines: list[str]) -> list[str]:
    prose = "\n".join(prose_lines)
    anchors = [match.group(2) for match in _HTML_ANCHOR_RE.finditer(prose)]
    anchors.extend(_MARKDOWN_ANCHOR_RE.findall(prose))
    return anchors


def _contributors_block(text: str) -> str | None:
    try:
        start = text.index(CONTRIB_START)
        end = text.index(CONTRIB_END, start) + len(CONTRIB_END)
    except ValueError:
        return None
    return text[start:end]


def strip_contributors_block(text: str) -> str:
    """Return ``text`` with the generated contributors avatar block normalized out."""
    block = _contributors_block(text)
    if block is None:
        return text
    return text.replace(block, f"{CONTRIB_START}\n{CONTRIB_END}", 1)


def _check_anchors(rel: str, prose_lines: list[str]) -> tuple[list[str], list[str]]:
    slugs, h2s = _heading_slugs_and_h2(prose_lines)
    findings = [
        f"{rel}: in-page anchor '#{anchor}' does not match any heading in this file"
        for anchor in _extract_in_page_anchors(prose_lines)
        if anchor not in slugs
    ]
    return findings, h2s


def _check_translation_parity(
    rel: str,
    text: str,
    en_urls: set[str],
    en_blocks: list[str],
    en_contrib: str | None,
    en_h2_count: int,
) -> list[str]:
    findings: list[str] = []

    rel_urls = find_relative_urls(text)
    for lineno, target in rel_urls:
        findings.append(f"{rel}:{lineno}: repo-relative URL '{target}' is not allowed")

    self_url = f"{BLOB_PREFIX}{rel}"
    en_url = f"{BLOB_PREFIX}README.md"
    actual_urls = _extract_external_urls(strip_contributors_block(text))
    expected_urls = (en_urls - {self_url}) | {en_url}

    if self_url in actual_urls:
        findings.append(f"{rel}: links to itself ({self_url})")
    missing = sorted(expected_urls - actual_urls)
    if missing:
        findings.append(f"{rel}: missing URL(s) from README.md: {', '.join(missing)}")
    extra = sorted(actual_urls - expected_urls)
    if extra:
        findings.append(f"{rel}: extra URL(s) not in README.md: {', '.join(extra)}")

    blocks, prose_lines = _split_fenced_blocks(text)
    if blocks != en_blocks:
        findings.append(
            f"{rel}: fenced code blocks differ from README.md "
            f"({len(blocks)} block(s) vs {len(en_blocks)})"
        )

    if en_contrib is not None:
        tr_contrib = _contributors_block(text)
        if tr_contrib is None:
            findings.append(f"{rel}: missing {CONTRIB_START} / {CONTRIB_END} markers")
        elif tr_contrib != en_contrib:
            findings.append(
                f"{rel}: contributors block differs from README.md "
                "(run `python scripts/ci/update_contributors.py`)"
            )

    anchor_findings, h2s = _check_anchors(rel, prose_lines)
    findings.extend(anchor_findings)
    if len(h2s) != en_h2_count:
        findings.append(
            f"{rel}: has {len(h2s)} level-2 headings, expected {en_h2_count} to match README.md"
        )
    return findings


def _git(repo: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed git executable with explicit args
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


def _resolve_merge_base(repo: Path, base: str) -> str | None:
    mb = _git(repo, ["merge-base", base, "HEAD"])
    if mb.returncode == 0 and mb.stdout.strip():
        return mb.stdout.strip()
    rev = _git(repo, ["rev-parse", "--verify", "--quiet", base])
    if rev.returncode == 0 and rev.stdout.strip():
        return rev.stdout.strip()
    return None


def _git_show(repo: Path, ref: str, rel: str) -> str | None:
    res = _git(repo, ["show", f"{ref}:{rel}"])
    return res.stdout if res.returncode == 0 else None


def check_diff_freshness(
    repo: Path,
    base: str,
    en_text: str,
    translations: dict[str, str],
) -> list[str]:
    """Fail if ``README.md`` body changed since ``base`` while any translation stayed unchanged."""
    merge_base = _resolve_merge_base(repo, base)
    if merge_base is None:
        return []
    base_en = _git_show(repo, merge_base, "README.md")
    if base_en is None:
        return []
    if strip_contributors_block(en_text) == strip_contributors_block(base_en):
        return []

    stale: list[str] = []
    for rel, current_text in sorted(translations.items()):
        base_tr = _git_show(repo, merge_base, rel)
        if base_tr is None:
            continue
        if strip_contributors_block(current_text) == strip_contributors_block(base_tr):
            stale.append(rel)

    if not stale:
        return []
    return [
        f"{rel}: README.md changed since {base} without updating this translation"
        for rel in stale
    ]


def check_repo(repo: Path, *, base: str = "") -> list[str]:
    """Validate ``README.md`` and every ``docs/i18n/README.*.md`` under ``repo``."""
    readme_path = repo / "README.md"
    if not readme_path.is_file():
        return ["README.md: missing root README.md"]

    en_text = readme_path.read_text(encoding="utf-8")
    findings: list[str] = [
        f"README.md:{lineno}: repo-relative URL '{target}' is not allowed"
        for lineno, target in find_relative_urls(en_text)
    ]

    en_blocks, en_prose = _split_fenced_blocks(en_text)
    en_anchor_findings, en_h2s = _check_anchors("README.md", en_prose)
    findings.extend(en_anchor_findings)

    en_urls = _extract_external_urls(strip_contributors_block(en_text))
    en_contrib = _contributors_block(en_text)
    if en_contrib is None:
        findings.append(f"README.md: missing {CONTRIB_START} / {CONTRIB_END} markers")

    i18n_dir = repo / "docs" / "i18n"
    on_disk = (
        {
            path.relative_to(repo).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(i18n_dir.glob("README.*.md"))
        }
        if i18n_dir.is_dir()
        else {}
    )

    linked_in_readme = set(_I18N_LINK_RE.findall(en_text))
    for missing_file in sorted(linked_in_readme - set(on_disk)):
        findings.append(f"README.md: links to missing translation '{missing_file}'")
    for unlinked_file in sorted(set(on_disk) - linked_in_readme):
        findings.append(
            f"{unlinked_file}: translation exists on disk but is not linked in README.md"
        )

    for rel, tr_text in on_disk.items():
        findings.extend(
            _check_translation_parity(rel, tr_text, en_urls, en_blocks, en_contrib, len(en_h2s))
        )

    if base:
        findings.extend(check_diff_freshness(repo, base, en_text, on_disk))

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--base",
        default="",
        help="Git base ref/SHA to enforce that README.md updates also update all translations.",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=REPO_ROOT,
        help="Repository root to inspect (default: this checkout).",
    )
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    findings = check_repo(args.repo, base=args.base)
    if findings:
        print(
            "check_readme_i18n_sync: FAILED - "
            "README.md and docs/i18n/README.*.md are out of sync:\n",
            file=sys.stderr,
        )
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        print(
            "\nWhenever README.md changes, update every docs/i18n/README.*.md translation "
            "in the same pull request.",
            file=sys.stderr,
        )
        return 1

    count = len(list((args.repo / "docs" / "i18n").glob("README.*.md")))
    scope = f" (diff base: {args.base})" if args.base else ""
    print(f"check_readme_i18n_sync: OK - README.md and {count} translation(s) are in sync{scope}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
