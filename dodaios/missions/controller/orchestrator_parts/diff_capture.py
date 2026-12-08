"""Capturing a task's diff and adding verified external evidence to it."""
from __future__ import annotations

from typing import TYPE_CHECKING

from dodaios.missions.controller import orchestrator as _o

if TYPE_CHECKING:
    from pathlib import Path

    from dodaios.missions.controller.orchestrator_parts._host_state import (
        ControllerHostState as _HostBase,
    )
else:
    _HostBase = object


class _DiffCaptureMixin(_HostBase):
    """Capturing a task's diff and adding verified external evidence to it."""

    def _capture_diff(self, worktree: Path) -> str:
        """Returns the worker's changes as a unified diff.

        Plain `git diff HEAD` only shows MODIFIED tracked files — it misses
        the worker's freshly created files (e.g. a new hello.py), which is
        exactly the most common task shape. We stage everything with
        `git add -A .` (real, full-content blobs) so new files appear as
        empty→content adds in `git diff HEAD`. The staging is confined to
        the throwaway per-task worktree (no commit, reset at cleanup).

        BUG-DIFF-EMPTY (2026-05-24): the previous `git add -N .`
        (intent-to-add) was a soft marker that registered new files with an
        EMPTY index blob AND removed them from `git ls-files --others`.
        On Windows git, `git diff HEAD` did not render the intent-to-add
        content, so a freshly-written file fell through BOTH detection
        paths → empty diff → the Critic deterministically returned
        "revise" → critic_loop_exhausted even though the worker had
        written the file correctly (live repro mission_019e5a0f, 3 empty
        iterations despite a real Write tool-call). Switching to `add -A`
        stages full blobs so `git diff HEAD` shows new files reliably.

        As a belt-and-braces guard we still enumerate `git ls-files
        --others --exclude-standard` and append any paths missed by the
        diff as comment lines (`# untracked-not-in-diff: …`). The Critic
        prompt reads the diff as text, so comment-prefixed lines are
        informational and don't require a parser change.

        Committed-deliverable capture (2026-07-03, mission 019f26d0-bb07): when
        the worktree records a BASE commit SHA (``read_worktree_base_sha``), we
        diff the index against that BASE rather than the live ``HEAD``. A worker
        that ``git commit``s its file advances ``HEAD`` past the deliverable, so
        ``git diff --cached HEAD`` renders EMPTY for it and the file is lost;
        diffing against the fork-point base surfaces committed AND uncommitted
        changes alike. Falls back to ``HEAD`` when no base was recorded (older /
        externally-created worktrees), so this is purely additive.

        All git calls are best-effort with a 10s cap; failure returns ""
        and logs at WARNING so the upstream Critic still gets a
        (truthful) empty diff rather than a stale one.
        """
        diff_base = _o.read_worktree_base_sha(worktree) or "HEAD"
        try:
            _o.subprocess.run(  # noqa: S603
                ["git", "add", "-A", "."],
                cwd=str(worktree),
                check=False,
                capture_output=True,
                text=True,
                # Force UTF-8: Windows subprocess defaults to cp1252, which
                # mojibakes git's UTF-8 path/content output and breaks
                # non-ASCII deliverable round-trip (HIGH finding 2026-05-27).
                encoding="utf-8",
                errors="replace",
                timeout=10.0,
                creationflags=_o.NO_WINDOW_CREATIONFLAGS,
            )
            r_diff = _o.subprocess.run(  # noqa: S603
                # `git add -A` stages full-content blobs, then `git diff
                # --cached HEAD` (index vs HEAD) renders newly-created files
                # reliably — including on Windows git, where plain `git diff
                # HEAD` (working-tree vs HEAD) intermittently returned EMPTY
                # for freshly-staged new files (live repro 2026-05-24). Verified
                # green: mission_019e5a52 captured a 2728-byte diff for a
                # worker-created file via this exact sequence.
                # `-c core.quotepath=false` keeps non-ASCII paths raw UTF-8
                # instead of octal-escaping them (HIGH finding 2026-05-27).
                # `diff_base` is the worktree's fork-point (or HEAD when none was
                # recorded) so a worker's own commits are still captured.
                ["git", "-c", "core.quotepath=false", "diff", "--cached", diff_base],
                cwd=str(worktree),
                check=False,
                capture_output=True,
                text=True,
                # Force UTF-8: Windows subprocess defaults to cp1252, which
                # mojibakes git's UTF-8 path/content output and breaks
                # non-ASCII deliverable round-trip (HIGH finding 2026-05-27).
                encoding="utf-8",
                errors="replace",
                timeout=10.0,
                creationflags=_o.NO_WINDOW_CREATIONFLAGS,
            )
            r_unt = _o.subprocess.run(  # noqa: S603
                ["git", "-c", "core.quotepath=false",
                 "ls-files", "--others", "--exclude-standard"],
                cwd=str(worktree),
                check=False,
                capture_output=True,
                text=True,
                # Force UTF-8: Windows subprocess defaults to cp1252, which
                # mojibakes git's UTF-8 path/content output and breaks
                # non-ASCII deliverable round-trip (HIGH finding 2026-05-27).
                encoding="utf-8",
                errors="replace",
                timeout=10.0,
                creationflags=_o.NO_WINDOW_CREATIONFLAGS,
            )
            diff = r_diff.stdout or ""
            untracked_lines = [
                ln.strip()
                for ln in (r_unt.stdout or "").splitlines()
                if ln.strip()
            ]
            # Only flag untracked entries that don't already appear in the
            # diff so we don't double-report a file `add -N` already
            # surfaced as an empty→content add.
            missed = [
                p for p in untracked_lines
                if f"b/{p}" not in diff and f"a/{p}" not in diff
            ]
            if missed:
                trailer = "\n# untracked-not-in-diff:\n" + "\n".join(
                    f"# - {p}" for p in missed
                )
                diff = (diff + trailer) if diff else trailer.lstrip("\n")
            # Strip the materialized worker-contract files (AGENTS.md etc.):
            # `git add -A` stages them despite .git/info/exclude, and they must
            # not reach the Critic (BUG-LIVE-05 false-APPROVE vector).
            return _o._strip_managed_persona_hunks(diff)
        except (_o.subprocess.TimeoutExpired, OSError) as exc:
            _o.logger.warning("git diff failed in %s: %s", worktree, exc)
            return ""

    def _augment_diff_with_external_writes(
        self, diff_text: str, stream_text: str, worktree: Path
    ) -> str:
        """Append on-disk-verified external deliverables to the captured diff.

        ``_capture_diff`` only sees the worktree. A task that legitimately
        targets an absolute path OUTSIDE the worktree (e.g. the user's
        ``Desktop\\M\\``) therefore yields an empty diff, which the Critic's
        GROUND-TRUTH-RULE fails deterministically — even when the file was
        created correctly (live mission_019e7abd, 2026-05-30: 3 empty
        iterations → ``critic_loop_exhausted`` while the 282-byte file sat on
        the Desktop). This helper restores ground truth: for every path the
        worker wrote with a real, non-errored ``Write``/``Edit`` tool_use
        (parsed from the stream) that (a) is absolute, (b) lies outside the
        worktree, and (c) actually exists on disk, it appends a
        ``diff --external-target`` block carrying the file's real on-disk bytes.

        Anti-hallucination is preserved: a write with no tool call, or with no
        file on disk, is never credited, so a hallucinated "I created the file"
        still falls through to the empty-diff veto.

        Best-effort: any per-file error is logged and skipped; never raises.
        """
        targets = _o.extract_write_targets(stream_text)
        if not targets:
            return diff_text
        try:
            wt_resolved = worktree.resolve()
        except OSError:
            # `absolute()` anchors the drive/root without a filesystem stat, so
            # the containment check still works if `resolve()` (which stats and
            # follows symlinks) fails on an exotic / offline path.
            wt_resolved = worktree.absolute()

        blocks: list[str] = []
        seen: set[str] = set()
        for raw in targets:
            try:
                p = _o.Path(raw)
            except (ValueError, OSError):
                continue
            if not p.is_absolute():
                # Relative paths resolve into the worktree → git diff covers them.
                continue
            try:
                pr = p.resolve()
            except OSError:
                pr = p
            if _o._path_is_within(pr, wt_resolved):
                continue  # in-worktree write — already in the captured diff
            key = str(pr)
            if key in seen:
                continue
            if not pr.is_file():
                continue  # hallucinated success / file vanished → do not credit
            try:
                raw_bytes = pr.read_bytes()
            except OSError as exc:
                _o.logger.warning(
                    "external-write verify: read %s failed: %s", pr, exc
                )
                continue
            seen.add(key)
            blocks.append(_o._format_external_write_block(pr, raw_bytes))
            _o.logger.info(
                "external-write verify: credited out-of-worktree deliverable "
                "%s (%d bytes)", pr, len(raw_bytes),
            )

        if not blocks:
            return diff_text
        trailer = "\n".join(blocks)
        if diff_text and diff_text.strip():
            return diff_text.rstrip("\n") + "\n" + trailer
        return trailer

    def _augment_diff_with_command_evidence(
        self, diff_text: str, stream_text: str
    ) -> str:
        """Append verified mutating git/GitHub commands to the captured diff.

        ``_capture_diff`` is worktree-scoped and a "commit and push" / "open a
        PR" task produces NO worktree file change — the work is a commit or a
        remote ref update, executed via the shell. The Critic's GROUND-TRUTH-RULE
        then fails the empty diff 3× → ``critic_loop_exhausted`` even though the
        push/PR succeeded (the dominant Git/GitHub false-negative bucket). This
        helper restores ground truth: for every recognised state-changing
        git/``gh`` command the worker ran with a real, NON-ERRORED result
        (parsed from the stream by :func:`extract_verified_commands`), it appends
        a ``diff --command-evidence`` block carrying the command + its real
        subprocess output.

        Anti-hallucination is preserved: read-only commands never match, and a
        command with no correlated/errored result is never credited — so a bare
        "I pushed it" claim still falls through to the empty-diff veto. The
        Critic remains the final judge of whether the command satisfied the goal.

        Best-effort: never raises.
        """
        try:
            commands = _o.extract_verified_commands(stream_text)
        except Exception as exc:  # broad-except: evidence parse must not crash the loop
            _o.logger.warning("command-evidence parse failed: %s", exc)
            return diff_text
        if not commands:
            return diff_text
        block = _o._format_command_evidence_block(list(commands))
        _o.logger.info(
            "command-evidence: credited %d verified git/GitHub command(s): %s",
            len(commands), [c[0][:60] for c in commands],
        )
        if diff_text and diff_text.strip():
            return diff_text.rstrip("\n") + "\n" + block
        return block

    def _augment_diff_with_desktop_action_evidence(
        self, diff_text: str, stream_text: str
    ) -> str:
        """Append verified desktop/process-launch commands to the captured diff.

        ``_capture_diff`` is worktree-scoped and a desktop-launch task
        ("open Explorer", "launch Chrome", "start the calculator") produces NO
        worktree file change — the deliverable is a running process. The
        Critic's GROUND-TRUTH-RULE then fails the empty diff 3×
        → ``critic_loop_exhausted`` even though the launch succeeded (a
        false-negative for app-open missions). This helper mirrors
        :meth:`_augment_diff_with_command_evidence` for the desktop-launch
        case: for every recognised launch command the worker ran with a real,
        NON-ERRORED result (parsed by :func:`extract_verified_desktop_actions`),
        it appends a ``diff --desktop-action-evidence`` block carrying the
        command + its real subprocess output (or the silent-spawn sentinel).

        Anti-hallucination is preserved: read-only commands never match, and a
        command with no correlated/errored result is never credited — so a bare
        "I opened Explorer" claim still falls through to the empty-diff veto.
        The Critic remains the final judge of whether the launch satisfied the
        goal.

        Best-effort: never raises.
        """
        try:
            actions = _o.extract_verified_desktop_actions(stream_text)
        except Exception as exc:  # broad-except: evidence parse must not crash the loop
            _o.logger.warning("desktop-action-evidence parse failed: %s", exc)
            return diff_text
        if not actions:
            return diff_text
        block = _o._format_desktop_action_evidence_block(list(actions))
        _o.logger.info(
            "desktop-action-evidence: credited %d verified launch command(s): %s",
            len(actions), [a[0][:60] for a in actions],
        )
        if diff_text and diff_text.strip():
            return diff_text.rstrip("\n") + "\n" + block
        return block
