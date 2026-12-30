"""AI-generated commit messages and pull request descriptions from git diffs.

Portions adapted from pingdotgg/t3code (diff-budgeted AI commit message and
pull request description generation), MIT License, Copyright (c) 2026
T3 Tools Inc. Full text: third_party/t3code/LICENSE.

Works offline or without a configured LLM via a deterministic heuristic fallback,
and uses the app's configured BrainManager when available.
"""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.agentic_ide.git_ops import GitError
from dodaios.core.git_safe import (
    all_but_args,
    not_checked,
    passive_git,
    printable,
    unchecked_edits,
    unchecked_files,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

_GIT_TIMEOUT_S = 20
_MAX_COMMIT_DIFF_CHARS = 14_000
_MAX_PR_DIFF_CHARS = 18_000

_NOISY_FILES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "uv.lock",
        "poetry.lock",
        "Cargo.lock",
        "composer.lock",
        "Gemfile.lock",
    }
)
_NOISY_SUFFIXES = (".min.js", ".min.css", ".map", ".lock", ".snap")

_COMMIT_SYSTEM_PROMPT = (
    "You write concise, accurate git commit messages in English using Conventional Commits "
    "(e.g. 'feat(scope): short summary' or 'fix: short summary'). "
    "Output ONLY the commit message text — no markdown fences, no commentary. "
    "Keep the subject line under 72 characters."
)

_PR_SYSTEM_PROMPT = (
    "You write clear, concise GitHub pull request titles and descriptions in English. "
    "Respond strictly in this format:\n"
    "TITLE: <one-line title under 72 chars>\n"
    "BODY:\n"
    "## Summary\n"
    "- <bullet points of key changes>\n"
)

LlmComplete = Callable[[str, str], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class CommitMessageResult:
    message: str
    used_ai: bool
    files_considered: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "message": self.message,
            "used_ai": self.used_ai,
            "files_considered": self.files_considered,
        }


@dataclass(frozen=True, slots=True)
class PullRequestCopy:
    title: str
    body: str
    used_ai: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "title": self.title,
            "body": self.body,
            "used_ai": self.used_ai,
        }


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    argv, env = passive_git(cwd, args)
    return subprocess.run(
        argv,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_GIT_TIMEOUT_S,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


def _is_noisy_path(rel_path: str) -> bool:
    name = Path(rel_path).name
    if name in _NOISY_FILES:
        return True
    lower = name.lower()
    return any(lower.endswith(sfx) for sfx in _NOISY_SUFFIXES)


def filter_and_truncate_patch(patch: str, *, max_chars: int) -> str:
    """Drop lockfile/minified hunks and enforce a strict character budget."""
    if not patch:
        return ""
    kept: list[str] = []
    chunks = re.split(r"(?=^diff --git )", patch, flags=re.MULTILINE)
    for chunk in chunks:
        if not chunk.strip():
            continue
        first_line = chunk.splitlines()[0] if chunk.splitlines() else ""
        m = re.match(r"^diff --git a/(.+?) b/(.+)$", first_line)
        if m and _is_noisy_path(m.group(2)):
            kept.append(f"[omitted noisy diff for {m.group(2)}]\n")
            continue
        kept.append(chunk)
    joined = "".join(kept)
    if len(joined) > max_chars:
        return joined[:max_chars] + "\n... [diff truncated]\n"
    return joined


def collect_commit_context(
    folder: str | Path, *, max_chars: int = _MAX_COMMIT_DIFF_CHARS
) -> tuple[str, list[str]]:
    """Collect stat + filtered patch for staged changes (falling back to working tree)."""
    cwd = Path(folder).expanduser()
    staged_names = _git(["diff", "--cached", "--name-only"], cwd).stdout.splitlines()
    staged_names = [n.strip() for n in staged_names if n.strip()]

    if staged_names:
        stat = _git(["diff", "--cached", "--stat", "--no-color"], cwd).stdout.strip()
        patch = _git(["diff", "--cached", "--no-color"], cwd).stdout
        files = staged_names
    else:
        # What is on disk behind a skipped filter may be a secret, and need not be an edit.
        try:
            hidden = unchecked_files(cwd)
            shown = all_but_args(hidden)
            edits = unchecked_edits(cwd, hidden)
        except (OSError, subprocess.SubprocessError) as exc:
            raise GitError(f"Git could not read the changes: {exc}") from exc
        unstaged = _git(["diff", "--name-only", *shown], cwd).stdout.splitlines()
        untracked = _git(["ls-files", "--others", "--exclude-standard"], cwd).stdout.splitlines()
        files = [n.strip() for n in [*unstaged, *untracked] if n.strip()] or printable(edits)
        stat = _git(["diff", "--stat", "--no-color", *shown], cwd).stdout.strip()
        patch = _git(["diff", "--no-color", *shown], cwd).stdout
        if untracked:
            untracked_block = "\n".join(f"new file: {u}" for u in untracked[:40])
            stat = f"{stat}\n{untracked_block}".strip()
        stat = f"{stat}\n{not_checked(edits)}".strip()

    filtered = filter_and_truncate_patch(patch, max_chars=max_chars)
    context = f"Changed files ({len(files)}):\n{stat}\n\nDiff:\n{filtered}".strip()
    return context, files


def collect_branch_context(
    folder: str | Path,
    *,
    base: str = "",
    branch: str = "",
    max_chars: int = _MAX_PR_DIFF_CHARS,
) -> tuple[str, list[str], list[str]]:
    """Collect commits, file list, and filtered diff for a feature branch vs base."""
    cwd = Path(folder).expanduser()
    head_ref = branch.strip() or "HEAD"
    base_ref = base.strip()
    if not base_ref:
        for candidate in ("origin/main", "main", "origin/master", "master"):
            if _git(["rev-parse", "--verify", "--quiet", candidate], cwd).returncode == 0:
                base_ref = candidate
                break

    if base_ref:
        range_spec = f"{base_ref}...{head_ref}"
        log_lines = _git(["log", "--oneline", f"{base_ref}..{head_ref}"], cwd).stdout.splitlines()
        commits = [line.strip() for line in log_lines if line.strip()]
        files = [
            line.strip()
            for line in _git(["diff", "--name-only", range_spec], cwd).stdout.splitlines()
            if line.strip()
        ]
        stat = _git(["diff", "--stat", "--no-color", range_spec], cwd).stdout.strip()
        patch = _git(["diff", "--no-color", range_spec], cwd).stdout
    else:
        commits = [
            line.strip()
            for line in _git(["log", "-n", "10", "--oneline", head_ref], cwd).stdout.splitlines()
            if line.strip()
        ]
        files = []
        stat = ""
        patch = ""

    filtered = filter_and_truncate_patch(patch, max_chars=max_chars)
    commits_text = "\n".join(commits[:30])
    context = (
        f"Commits:\n{commits_text}\n\n"
        f"Changed files ({len(files)}):\n{stat}\n\n"
        f"Diff:\n{filtered}"
    ).strip()
    return context, commits, files


def _clean_llm_text(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def fallback_commit_message(files: list[str]) -> str:
    if not files:
        return "chore: update files"
    if len(files) == 1:
        return f"chore: update {Path(files[0]).name}"
    top_dirs = {Path(f).parts[0] for f in files if Path(f).parts}
    scope = next(iter(top_dirs)) if len(top_dirs) == 1 else ""
    prefix = f"chore({scope})" if scope else "chore"
    return f"{prefix}: update {len(files)} files"


def fallback_pr_copy(commits: list[str], files: list[str]) -> PullRequestCopy:
    if commits:
        first = commits[0].split(" ", 1)[1] if " " in commits[0] else commits[0]
        title = first.strip()[:72]
    else:
        title = fallback_commit_message(files)[:72]
    bullets = [f"- {c.split(' ', 1)[1] if ' ' in c else c}" for c in commits[:10]]
    if not bullets and files:
        bullets = [f"- Update `{f}`" for f in files[:10]]
    body = "## Summary\n" + ("\n".join(bullets) if bullets else "- Update branch changes")
    return PullRequestCopy(title=title, body=body, used_ai=False)


def parse_pr_copy(raw: str, fallback: PullRequestCopy) -> PullRequestCopy:
    cleaned = _clean_llm_text(raw)
    title_match = re.search(r"^TITLE:\s*(.+)$", cleaned, flags=re.MULTILINE)
    body_match = re.search(r"^BODY:\s*\n?(.*)$", cleaned, flags=re.MULTILINE | re.DOTALL)
    title = title_match.group(1).strip()[:72] if title_match else fallback.title
    body = body_match.group(1).strip() if body_match else cleaned
    if not title:
        title = fallback.title
    if not body:
        body = fallback.body
    return PullRequestCopy(title=title, body=body, used_ai=True)


def make_brain_completer(brain_manager: Any) -> LlmComplete | None:
    """Wrap Dodaios's BrainManager into a simple ``(system, user) -> str`` coroutine."""
    if brain_manager is None:
        return None
    generate = getattr(brain_manager, "generate", None)
    if generate is None:
        return None

    async def _complete(system_prompt: str, user_prompt: str) -> str:
        res = await generate(
            prompt=user_prompt,
            system_prompt=system_prompt,
            max_tokens=300,
        )
        text = getattr(res, "text", None) or getattr(res, "content", None) or str(res or "")
        return str(text)

    return _complete


async def generate_commit_message(
    folder: str | Path,
    *,
    llm_complete: LlmComplete | None = None,
) -> CommitMessageResult:
    """Generate a commit message from the repo's staged or working-tree diff."""
    context, files = await asyncio.to_thread(collect_commit_context, folder)
    if not files:
        return CommitMessageResult(message="", used_ai=False, files_considered=0)
    fallback = fallback_commit_message(files)
    if llm_complete is None:
        return CommitMessageResult(message=fallback, used_ai=False, files_considered=len(files))
    try:
        raw = await llm_complete(_COMMIT_SYSTEM_PROMPT, context)
        cleaned = _clean_llm_text(raw)
        if cleaned:
            return CommitMessageResult(message=cleaned, used_ai=True, files_considered=len(files))
    except Exception as exc:  # noqa: BLE001  # broad-except: LLM provider boundary, fallback copy
        log.warning("git_ai_copy: commit message LLM generation failed, using fallback: %s", exc)
    return CommitMessageResult(message=fallback, used_ai=False, files_considered=len(files))


async def generate_pr_copy(
    folder: str | Path,
    *,
    base: str = "",
    branch: str = "",
    llm_complete: LlmComplete | None = None,
) -> PullRequestCopy:
    """Generate a PR title and markdown summary body for a branch."""
    context, commits, files = await asyncio.to_thread(
        collect_branch_context, folder, base=base, branch=branch
    )
    fallback = fallback_pr_copy(commits, files)
    if llm_complete is None or (not commits and not files):
        return fallback
    try:
        raw = await llm_complete(_PR_SYSTEM_PROMPT, context)
        if raw and raw.strip():
            return parse_pr_copy(raw, fallback)
    except Exception as exc:  # noqa: BLE001  # broad-except: LLM provider boundary, fallback copy
        log.warning("git_ai_copy: PR copy LLM generation failed, using fallback: %s", exc)
    return fallback
