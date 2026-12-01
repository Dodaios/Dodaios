"""Archiving task artifacts, partial results and workspace restore."""
from __future__ import annotations

from typing import TYPE_CHECKING

from dodaios.missions.controller import orchestrator as _o

if TYPE_CHECKING:
    from pathlib import Path

    from dodaios.missions.controller.decomposer import MissionPlan
    from dodaios.missions.controller.orchestrator_parts._host_state import (
        ControllerHostState as _HostBase,
    )
else:
    _HostBase = object


class _ArchiveMixin(_HostBase):
    """Archiving task artifacts, partial results and workspace restore."""

    def _archive_task_artifacts(
        self,
        *,
        worktree: Path,
        mission_dir: Path,
        task_id: str,
        drain_iteration_diffs: bool = True,
    ) -> Path | None:
        """Persist the worker's outputs out of the worktree so they survive
        the per-task cleanup.

        Writes (under ``<mission_dir>/tasks/<task_id[:13]>/artifacts/``):
        - ``diff.iter<N>.patch`` — one file per critic-loop iteration that
          actually ran, capturing the worktree state right after that
          iteration's worker finished. Preserves real work from earlier
          iterations even when later iterations land a no-op edit that
          reverts the diff back to empty (live repro mission_019e3288,
          2026-05-16: iter0=1237B, iter1+iter2=0B because the Critic
          crashed on iter0's review and Sonnet then re-applied an
          already-applied Edit).
        - ``diff.patch`` — copy of the *largest non-empty* ``diff.iter<N>``,
          for backward compatibility with consumers that resolve by name.
          Falls back to a fresh `git diff HEAD` of the worktree when no
          per-iter captures exist (rare: only when this helper is called
          out-of-band from a test fixture).
        - ``files/<rel>`` — a synchronized snapshot of the latest deliverable
          files. Earlier iteration content remains recoverable from the
          ``diff.iter<N>.patch`` history, but a deleted or renamed draft must
          never survive here as if it were the final output.

        ``drain_iteration_diffs=False`` creates a crash-safe draft snapshot
        while retaining the in-memory per-iteration history for later critic
        rounds. The final cleanup call uses the default ``True`` and releases
        that history. All git operations are best-effort with a 10s cap.
        Returns the artifacts directory on success, ``None`` on irrecoverable
        failure (the upstream finally still runs the worktree cleanup either
        way).
        """
        try:
            artifacts = mission_dir / "tasks" / task_id[:13] / "artifacts"
            artifacts.mkdir(parents=True, exist_ok=True)

            # Read or drain per-iteration captures. Draft-time snapshots retain
            # the list so later rounds and the final cleanup can still choose
            # the best diff; final archival pops it to prevent process-lifetime
            # growth. `getattr` keeps bare unit-test fixtures functional.
            iter_map = getattr(self, "_task_iter_diffs", None)
            if iter_map is None:
                per_iter: list[tuple[int, str]] = []
            elif drain_iteration_diffs:
                per_iter = iter_map.pop(task_id, [])
            else:
                per_iter = list(iter_map.get(task_id, []))
            for it_idx, diff_text in per_iter:
                (artifacts / f"diff.iter{it_idx}.patch").write_text(
                    diff_text or "", encoding="utf-8"
                )
            # Choose the largest non-empty captured diff as the canonical
            # `diff.patch`. Ties broken by *earliest* iteration: iter0
            # typically reflects the worker's first honest attempt before
            # the loop machinery overwrites it.
            best_diff: str | None = None
            best_iter: int | None = None
            for it_idx, diff_text in per_iter:
                if not diff_text or not diff_text.strip():
                    continue
                if best_diff is None or len(diff_text) > len(best_diff):
                    best_diff = diff_text
                    best_iter = it_idx
                elif (
                    len(diff_text) == len(best_diff)
                    and best_iter is not None
                    and it_idx < best_iter
                ):
                    best_diff = diff_text
                    best_iter = it_idx

            # Order matters: enumerate untracked files BEFORE `git add -N`,
            # because `add -N` enters them into the index and `ls-files
            # --others` then stops listing them. We still need the list
            # later to copy file contents verbatim — diff format only
            # records paths for new files, not their bytes.
            #
            # TWO enumerations, unioned (2026-05-27 hardening audit):
            #   1. `--others --exclude-standard` → untracked, NOT ignored.
            #   2. `--others --ignored --exclude-standard` → untracked AND
            #      matched by a .gitignore pattern. A worker deliverable named
            #      with an ignored pattern (e.g. `output.log` under the repo's
            #      `/*.log`, or anything under `dist/`) is invisible to (1) and
            #      to the staged diff, so without (2) it is silently lost when
            #      the worktree is removed (MEDIUM finding
            #      `archive-untracked-copy-relies-on-git-enumeration`).
            # `-c core.quotepath=false` keeps non-ASCII names raw UTF-8.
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
            r_unt_ign = _o.subprocess.run(  # noqa: S603
                ["git", "-c", "core.quotepath=false",
                 "ls-files", "--others", "--ignored", "--exclude-standard"],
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
            untracked: list[str] = []
            for _src in (r_unt.stdout or "", r_unt_ign.stdout or ""):
                for ln in _src.splitlines():
                    rel = ln.strip()
                    if rel and rel not in untracked:
                        untracked.append(rel)

            # THIRD enumeration — files the worker COMMITTED (2026-07-03, mission
            # 019f26d0-bb07). A committed deliverable is tracked, so neither
            # `ls-files --others` above nor the staged `git diff HEAD` sees it,
            # and it is lost when the worktree is pruned. When a base commit was
            # recorded (`read_worktree_base_sha`), enumerate every file
            # added/copied/modified/renamed between the base and the current HEAD
            # and union them in — they exist on disk in the worktree (a commit
            # does not remove the working-tree file) and are copied verbatim
            # below like any other deliverable. `--diff-filter=ACMR` excludes
            # deletions (D) so a removed file is never resurrected as an empty
            # copy. Best-effort: no base / a git hiccup just falls back to the
            # untracked-only behaviour.
            archive_base = _o.read_worktree_base_sha(worktree)
            if archive_base:
                r_committed = _o.subprocess.run(  # noqa: S603
                    ["git", "-c", "core.quotepath=false", "diff",
                     "--name-only", "--diff-filter=ACMR", archive_base, "HEAD"],
                    cwd=str(worktree),
                    check=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10.0,
                    creationflags=_o.NO_WINDOW_CREATIONFLAGS,
                )
                for ln in (r_committed.stdout or "").splitlines():
                    rel = ln.strip()
                    if rel and rel not in untracked:
                        untracked.append(rel)

            # `git add -A .` stages full-content blobs so new files show
            # up in `git diff HEAD` with their bytes (2026-05-24: was
            # `add -N`, whose empty intent-to-add blob made new files
            # invisible to `git diff HEAD` on Windows git). `ls-files
            # --others` above already captured the untracked names for the
            # verbatim copies below, so the copy path is unaffected.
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
                # `--cached HEAD` (index vs HEAD) after `git add -A` shows
                # newly-created files reliably; plain `git diff HEAD`
                # (working-tree vs HEAD) returned EMPTY for freshly-staged
                # new files on Windows git, even though the blob was real
                # (live proof mission_019e5a16: `git diff --cached` showed
                # "+opus direct works" while `git diff HEAD` was empty).
                # `-c core.quotepath=false` keeps non-ASCII paths raw UTF-8
                # instead of octal-escaping them (HIGH finding 2026-05-27).
                # Diff against the recorded base (fork-point) when present so the
                # fallback diff.patch includes files the worker committed; else
                # HEAD (unchanged pre-fix behaviour).
                ["git", "-c", "core.quotepath=false", "diff", "--cached",
                 archive_base or "HEAD"],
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
            current_diff = _o._strip_managed_persona_hunks(r_diff.stdout or "")
            final_diff = (
                best_diff
                if best_diff is not None
                else current_diff
            )
            # best_diff is already stripped (it comes from _capture_diff); the
            # r_diff fallback is not — strip managed contract files either way
            # so the archived diff.patch never shows AGENTS.md etc.
            final_diff = _o._strip_managed_persona_hunks(final_diff)
            (artifacts / "diff.patch").write_text(
                final_diff, encoding="utf-8"
            )
            # Recover current new-file paths the ``git ls-files --others`` call
            # missed because earlier ``_capture_diff`` invocations had
            # already run ``git add -A`` (live 2026-05-27 regression
            # mission_019e6858-ab9a: SUCCESS but artifacts/files/ empty).
            # Use the fresh worktree diff, not the largest historical diff:
            # the latter may name a first draft that a later worker deleted or
            # renamed. Per-iteration patches preserve that history separately.
            for _np in _o._extract_new_file_paths_from_diff(current_diff):
                if _np not in untracked:
                    untracked.append(_np)
            # Drop managed worker-contract files (AGENTS.md etc.) and
            # build/state/junk dirs — the `--ignored` union widens what we
            # enumerate, so this filter keeps artifacts/files/ to genuine
            # deliverables (no Outputs-UI garbage, the Wave-3 invariant).
            untracked = [rel for rel in untracked if _o._is_deliverable_path(rel)]
            # Drop generator/build scripts whose only purpose is to emit a
            # sibling DOCUMENT deliverable that survives in the set (e.g. a
            # generate_guide.py that writes city_guide.html as an embedded
            # literal). The script is process scratch the user did not ask for —
            # live forensic 2026-06-22 (mission_019ef099): a "make me one HTML
            # file" mission shipped the HTML PLUS its Python generator, which the
            # user opened and saw "only code". Safe by construction: the emitted
            # document is never script-typed, so it always survives.
            if untracked:
                _generators = _o.find_generator_scripts(
                    untracked, lambda rel: _o._safe_read_text(worktree / rel)
                )
                if _generators:
                    untracked = [r for r in untracked if r not in _generators]
            files_root = artifacts / "files"
            # ``files`` is the canonical latest snapshot. Rebuild it on every
            # draft/final archive so deleted and renamed first drafts cannot be
            # mistaken for the current deliverable. Historical bytes remain in
            # the per-iteration patches written above. Build the entire new
            # tree beside the canonical one before promotion: a copy failure
            # must leave the last durable snapshot untouched.
            staged_root = _o.Path(
                _o.tempfile.mkdtemp(prefix=".files-next-", dir=str(artifacts))
            )
            previous_root = staged_root.with_name(
                staged_root.name.replace(".files-next-", ".files-previous-", 1)
            )
            try:
                for rel in untracked:
                    src = worktree / rel
                    if not src.is_file():
                        # Skip directories, broken symlinks etc. — only
                        # regular files round-trip cleanly via copy2.
                        continue
                    dst = staged_root / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    _o.shutil.copy2(src, dst)

                # Path.replace is a same-volume rename because both trees are
                # siblings. Keep the prior directory under a unique backup
                # name until the new tree is canonical; if promotion fails,
                # roll it back. This portable two-phase swap works on Windows,
                # macOS, and Linux without relying on platform-specific rename
                # exchange flags.
                moved_previous = False
                if files_root.exists():
                    _o._rename_with_retry(files_root, previous_root)
                    moved_previous = True
                try:
                    _o._rename_with_retry(staged_root, files_root)
                except OSError:
                    if (
                        moved_previous
                        and previous_root.exists()
                        and not files_root.exists()
                    ):
                        _o._rename_with_retry(previous_root, files_root)
                    raise
                if moved_previous:
                    _o.shutil.rmtree(previous_root, ignore_errors=True)
            finally:
                # No-op after successful promotion. On a copy/promotion error,
                # remove only the unpublished staging tree; never the prior
                # canonical snapshot (or its rollback copy).
                if staged_root.exists():
                    _o.shutil.rmtree(staged_root, ignore_errors=True)
            return artifacts
        except (_o.subprocess.TimeoutExpired, OSError) as exc:
            _o.logger.warning(
                "artifact archive failed in %s: %s", worktree, exc
            )
            return None

    def _read_stream_log(self, log_dir: Path) -> str:
        """Reads stream.jsonl as text for the critic log summarizer."""
        stream_path = log_dir / "stream.jsonl"
        if not stream_path.exists():
            return ""
        try:
            return stream_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            _o.logger.warning("Read stream.jsonl failed: %s", exc)
            return ""

    def _restore_task_workspace(self, worktree: Path, artifacts: Path) -> bool:
        """Put a parked step's archived work back into its fresh workspace.

        ``diff.patch`` first (it carries edits to existing files and the full
        content of new ones); when it does not apply — the repository moved
        on since — the ``files/`` deliverable snapshot is copied instead.
        Worker thread only. Returns True when anything was restored.
        """
        try:
            patch = artifacts / "diff.patch"
            if patch.is_file() and patch.stat().st_size > 0:
                result = _o.subprocess.run(  # noqa: S603
                    ["git", "apply", "--whitespace=nowarn", str(patch)],
                    cwd=str(worktree),
                    check=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30.0,
                    creationflags=_o.NO_WINDOW_CREATIONFLAGS,
                )
                if result.returncode == 0:
                    _o.logger.info("Restored partial work into %s from %s", worktree, patch)
                    return True
                _o.logger.warning(
                    "Partial-work patch %s does not apply (%s) — restoring the "
                    "file snapshot instead",
                    patch, (result.stderr or "").strip()[:200],
                )
            files_root = artifacts / "files"
            copied = 0
            if files_root.is_dir():
                for src in files_root.rglob("*"):
                    if not src.is_file():
                        continue
                    dst = worktree / src.relative_to(files_root)
                    if not _o._path_is_within(dst, worktree):
                        continue
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    _o.shutil.copy2(src, dst)
                    copied += 1
            if copied:
                _o.logger.info("Restored %d saved file(s) into %s", copied, worktree)
            return copied > 0
        except (OSError, _o.subprocess.SubprocessError):
            # The worker then starts from a clean workspace; the archived work
            # stays on disk untouched.
            _o.logger.warning("Restoring partial work into %s failed", worktree, exc_info=True)
            return False

    def _collect_partial_artifacts(
        self, mission_id: str, plan: MissionPlan | None
    ) -> list[str]:
        """Enumerate per-iter diff files we kept for this mission.

        Reads from ``<mission_dir>/tasks/<task_id[:13]>/artifacts/`` which
        ``_archive_task_artifacts`` populates as the per-task `finally`
        runs (so by the time `_fail_mission` calls this, every captured
        iteration is already on disk). Returns absolute paths as strings
        so the failure event carries actionable references the user (or
        a replay tool) can `git apply` against the original worktree.

        Returns an empty list when the mission directory isn't laid out
        yet (decompose-failed path) or no per-iter captures exist.
        """
        mission_dir = self._isolation_root / f"mission_{mission_id[:13]}"
        if not mission_dir.exists():
            return []

        out: list[str] = []
        task_ids: list[str] = []
        if plan is not None:
            task_ids = [s.task_id for s in plan.steps]
        else:
            # Defensive: best-effort enumerate from the on-disk layout.
            tasks_root = mission_dir / "tasks"
            if tasks_root.is_dir():
                task_ids = [p.name for p in tasks_root.iterdir() if p.is_dir()]

        for task_id in task_ids:
            artifacts = mission_dir / "tasks" / task_id[:13] / "artifacts"
            if not artifacts.is_dir():
                continue
            for patch in sorted(artifacts.glob("diff.iter*.patch")):
                try:
                    if patch.stat().st_size > 0:
                        out.append(str(patch.resolve()))
                except OSError:
                    continue
            # Fall through and also surface the canonical `diff.patch`
            # when no per-iter files made it (e.g. the helper hit an
            # OSError before populating them).
            canonical = artifacts / "diff.patch"
            try:
                if (
                    not any(p.startswith(str(artifacts)) for p in out)
                    and canonical.is_file()
                    and canonical.stat().st_size > 0
                ):
                    out.append(str(canonical.resolve()))
            except OSError:
                continue

        return out
