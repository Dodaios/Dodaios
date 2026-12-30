"""Keep a desktop app that runs from a git checkout on the newest ``main``.

Work lands on ``main`` through pull requests merged on GitHub; the desktop app
runs the code in the checkout it was started from. Without a nudge that
checkout stays on whatever commit it had, so merged work only shows once
somebody pulls, rebuilds the frontend and restarts. :class:`MainFollower` is
that nudge, for a person who opted in (``[agentic_ide] follow_main``):

* Every minute or so it fetches ``origin/main``. When the checkout is on
  ``main`` and ``origin`` is ahead, it fast-forwards. Never a merge, rebase,
  reset or stash: a checkout with local commits, or with a local edit the
  incoming commits would overwrite, is left alone and the reason reported.
* The built frontend bundle (``dodaios/ui/web/dist``) is this follower's to
  rebuild, so local copies of it never block the fast-forward.
* A git command that writes the checkout (``merge``, ``checkout``, ``clean``) is
  never killed on a short timer: killed mid-write it leaves ``.git/index.lock``
  behind and a work tree half way to the new commit. When that happens anyway
  (a crash, a power cut, another tool's timeout), the follower recovers by
  itself: a lock older than :data:`STALE_LOCK_S` that no running git process
  can hold is removed, and files a killed fast-forward already brought to
  ``origin/main``'s content are put back so the fast-forward can run again. A
  file with any other content is a person's edit and is never touched.
* A change under the frontend source rebuilds the bundle; open windows reload
  themselves once the new bundle is on disk (``lib/bundleWatch.ts``).
* A change to the Python code needs a restart. It happens when nothing would be
  lost: no mission running, no live voice call, no speech session. Coding agent
  panes live in their own terminal host and survive it. Until then the status
  says a restart is pending.
* Restarts are spaced. On a day with many merges every one that touched Python
  restarted the app, nine to sixteen times (counted 2026-12-15), and each
  restart is a minute or more of a window that is loading. The app therefore
  runs for at least ``[agentic_ide] follow_main_restart_gap_minutes`` before it
  restarts itself for new code; merges that land meanwhile are fetched and
  their frontend built as before, and one restart then loads them all. 0
  restarts at once.
* The checkout also moves without the follower: a coding agent's done gate
  fast-forwards it after its own merge, a person pulls. The follower notices
  that ``HEAD`` is no longer the commit it last handled and does the same
  rebuild and restart for it. Without that the app kept running the old code
  and serving the old bundle until the next update it happened to make itself.

Only the instance that owns the ambient duties follows, and only a checkout
whose top level is the folder this package was imported from: a linked
worktree, a dev instance or an installed copy never pulls.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.core.git_safe import passive_git, person_git_prefix
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

#: Seconds between two looks at ``origin/main``.
INTERVAL_S = 60.0
#: The first look waits this long, so it never competes with the app's boot.
FIRST_DELAY_S = 45.0
#: Reads and fetches: one given up on leaves nothing half written.
_GIT_TIMEOUT_S = 120.0
#: Commands that write the work tree and the index. On Windows a fast-forward that
#: rewrites thousands of bundle files (a virus scanner looking at each) can take
#: minutes; killed, it leaves a stale index.lock and a half-updated checkout, so it
#: gets all the time it needs.
GIT_WRITE_TIMEOUT_S = 30 * 60.0
_BUILD_TIMEOUT_S = 20 * 60.0
_INSTALL_TIMEOUT_S = 15 * 60.0
_COMPILE_TIMEOUT_S = 5 * 60.0

#: The package folder this module lives in, as git names it ("jarvis" or a later name).
PACKAGE = Path(__file__).resolve().parents[1].name
DIST = f"{PACKAGE}/ui/web/dist"
FRONTEND = f"{PACKAGE}/ui/web/frontend"
ELECTRON_SHELL = f"{PACKAGE}/ui/electron_shell"
#: Python outside these folders is never loaded by the running app.
_NOT_APP_CODE = ("tests/", "scripts/", "docs/", "tools/")
_NPM_INPUTS = {f"{FRONTEND}/package.json", f"{FRONTEND}/package-lock.json"}
#: The package file: its entry points are the app's plugin catalogue.
_PACKAGE_FILE = "pyproject.toml"
_PIP_INPUTS = {_PACKAGE_FILE, "requirements.txt"}
#: A git lock this old belongs to no running command: one that was killed left it.
STALE_LOCK_S = 10 * 60.0
#: ``npm run`` script that bundles without the type check, and the variable that
#: tells the bundler's own type-check gate (``vite-plugins/missingNameGate.ts``)
#: the source was checked already. See :meth:`MainFollower._build`.
BUNDLE_SCRIPT = "bundle"
SOURCE_CHECKED_ENV = "DODAIOS_BUNDLE_SOURCE_CHECKED"


@dataclass(slots=True)
class FollowStatus:
    enabled: bool = False
    #: The checkout can follow (a git checkout on ``main`` with an ``origin``).
    eligible: bool = False
    #: Why it does not follow, or what blocked the last update, in one sentence.
    reason: str = ""
    head: str = ""
    remote: str = ""
    last_check: float = 0.0
    last_update: float = 0.0
    #: The subject of the newest commit the last update brought in.
    last_subject: str = ""
    #: Updating, building or installing right now.
    busy: str = ""
    restart_pending: bool = False
    #: A pending restart is held until then (epoch s) so restarts are spaced; 0 = not held.
    restart_not_before: float = 0.0
    #: Local edits that stop the fast-forward.
    blocked_by: list[str] = field(default_factory=list)
    #: When a git lock that blocks the update was last written (epoch s); 0 = none.
    lock_since: float = 0.0
    #: That lock is older than :data:`STALE_LOCK_S`: offered for removal.
    lock_stale: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _run(
    args: list[str],
    cwd: Path,
    *,
    timeout: float = _GIT_TIMEOUT_S,
    read_only: bool = False,
    stdin: str | None = None,
    extra_env: dict[str, str] | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``args``; a timeout or a program that cannot start comes back as a failure."""
    env = dict(os.environ if env is None else env)
    env.update(extra_env or {})
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    # Following main never downloads Git LFS objects: older commits carry LFS
    # pointers for large binaries, and moving across them must not pull those.
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    if read_only:
        # A read never takes the index lock (``git status`` would refresh the index
        # under it), so a read that is given up on can never leave one behind.
        env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        return subprocess.run(
            args,
            cwd=str(cwd),
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=env,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except subprocess.TimeoutExpired:
        logger.warning("Follow main: {} did not finish within {:.0f} s.", args[:4], timeout)
        return subprocess.CompletedProcess(args, 124, "", f"timed out after {timeout:.0f} s")
    except OSError as exc:
        logger.warning("Follow main: {} could not run: {}", args[:4], exc)
        return subprocess.CompletedProcess(args, 127, "", str(exc))


def _git(
    args: list[str], root: Path, *, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """A git command that only reads: short timeout, starts nothing the checkout names."""
    try:
        argv, env = passive_git(root, args)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Follow main: git {} could not run: {}", args[:2], exc)
        return subprocess.CompletedProcess(args, 127, "", str(exc))
    return _run(argv, root, read_only=True, stdin=stdin, env=env)


def _git_filtered(
    args: list[str], root: Path, *, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """A fetch, or a read that only the checkout's content filters can answer.

    Agent worktrees share this checkout's config, so its hooks stay off here and in
    :func:`_git_write`.
    """
    return _run([*person_git_prefix(hooks=False), *args], root, read_only=True, stdin=stdin)


def _git_write(
    args: list[str], root: Path, *, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """A git command that writes the work tree or the index: never killed on a short timer."""
    return _run(
        [*person_git_prefix(hooks=False), *args],
        root,
        timeout=GIT_WRITE_TIMEOUT_S,
        stdin=stdin,
    )


def _last_line(result: subprocess.CompletedProcess[str]) -> str:
    lines = [
        line.strip() for line in (result.stderr or result.stdout or "").splitlines() if line.strip()
    ]
    return lines[-1] if lines else f"exit code {result.returncode}"


def _blocking(result: subprocess.CompletedProcess[str]) -> tuple[list[str], list[str]]:
    """(tracked files with local changes, untracked files) that a refused merge names."""
    tracked: list[str] = []
    untracked: list[str] = []
    into: list[str] | None = None
    for line in (result.stderr or "").splitlines():
        if "untracked working tree files" in line:
            into = untracked
            continue
        if "would be overwritten" in line:
            into = tracked
            continue
        if into is not None:
            if line.startswith(("\t", "    ")) and line.strip():
                into.append(line.strip())
            elif line.strip():
                into = None
    return tracked, untracked


def _overwritten(result: subprocess.CompletedProcess[str]) -> list[str]:
    """The files git names when local edits would be overwritten by a merge."""
    tracked, untracked = _blocking(result)
    return tracked + untracked


@dataclass(frozen=True, slots=True)
class GitProcess:
    """A running process whose name starts with ``git``; ``None`` = could not be read."""

    name: str
    cwd: str | None
    cmdline: list[str] | None


def list_git_processes() -> list[GitProcess] | None:
    """Every running git process, or ``None`` when that cannot be found out."""
    try:
        import psutil
    except ImportError:  # no psutil: cannot tell, keep the lock
        return None
    found: list[GitProcess] = []
    try:
        for proc in psutil.process_iter(["name"]):
            name = str(proc.info.get("name") or "")
            if not name.lower().startswith("git"):
                continue
            cwd: str | None = None
            cmdline: list[str] | None = None
            try:
                cwd = proc.cwd()
            except psutil.NoSuchProcess:  # ended meanwhile: holds nothing
                continue
            except (psutil.Error, OSError):  # unreadable cwd: cmdline still checked
                pass
            try:
                cmdline = list(proc.cmdline())
            except psutil.NoSuchProcess:  # ended meanwhile: holds nothing
                continue
            except (psutil.Error, OSError):  # unreadable cmdline: matched by cwd
                pass
            found.append(GitProcess(name, cwd, cmdline))
    except (psutil.Error, OSError):  # unreadable table: keep the lock
        return None
    return found


def _inside(path: str, root: Path) -> bool:
    try:
        resolved = os.path.normcase(os.path.abspath(path))
        top = os.path.normcase(os.path.abspath(root))
    except (OSError, ValueError):  # unresolvable: not inside
        return False
    return resolved == top or resolved.startswith(top.rstrip("\\/") + os.sep)


def git_works_in(root: Path, processes: Iterable[GitProcess] | None) -> bool | None:
    """Is a git process working in ``root``? ``None`` when that cannot be told.

    A process counts when its working folder is inside ``root`` or its command line
    names ``-C <a folder inside root>``. One whose working folder cannot be read
    might be working here, so it makes the answer unknown unless another process
    already answers yes.
    """
    if processes is None:
        return None
    unknown = False
    for proc in processes:
        args = proc.cmdline or []
        for flag, value in zip(args, args[1:], strict=False):
            if flag == "-C" and _inside(os.path.join(proc.cwd or "", value), root):
                return True
        if proc.cwd is None:
            unknown = True
        elif _inside(proc.cwd, root):
            return True
    return None if unknown else False


def package_root() -> Path:
    """The folder the running ``jarvis`` package was imported from (its parent)."""
    return Path(__file__).resolve().parents[2]


class MainFollower:
    """Fetch, fast-forward, rebuild and restart, one round per :meth:`tick`."""

    def __init__(
        self,
        root: Path,
        *,
        enabled: Callable[[], bool],
        idle: Callable[[], bool],
        restart: Callable[[], bool],
        npm: str | None = None,
        python: str | None = None,
        processes: Callable[[], Iterable[GitProcess] | None] = list_git_processes,
        restart_gap_s: Callable[[], float] = lambda: 0.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.root = root
        self._restart_gap_s = restart_gap_s
        self._clock = clock
        #: When this app started, on ``clock``: a restart for new code waits
        #: until the app has run for the gap.
        self._running_since = clock()
        self._processes = processes
        self._enabled = enabled
        self._idle = idle
        self._restart = restart
        self._npm = npm
        self._python = python or sys.executable
        self.status = FollowStatus()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._logged_reason = ""
        #: The commit whose bundle is built and whose restart is accounted for:
        #: the one this process started from, then every one handled since.
        self._handled_head = ""

    # ------------------------------------------------------------ lifecycle

    def start(self, *, first_delay: float = FIRST_DELAY_S, interval: float = INTERVAL_S) -> None:
        if self._thread is not None:
            return

        def loop() -> None:
            if self._stop.wait(first_delay):
                return
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception as exc:  # noqa: BLE001 -- a failed round must not end the follower
                    logger.opt(exception=exc).warning("Follow main: a round failed.")
                    self.status.busy = ""
                    self.status.reason = str(exc)
                self._wake.wait(interval)
                self._wake.clear()

        self._thread = threading.Thread(target=loop, name="jarvis-follow-main", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def poke(self) -> None:
        """Look again now instead of at the next interval."""
        self._wake.set()

    # ------------------------------------------------------------ one round

    def _note(self, reason: str) -> None:
        self.status.reason = reason
        if reason and reason != self._logged_reason:
            logger.info("Follow main: {}", reason)
        self._logged_reason = reason

    def _eligible(self) -> bool:
        top = _git(["rev-parse", "--show-toplevel"], self.root)
        if top.returncode != 0:
            self._note("This app does not run from a git checkout.")
            return False
        if Path(top.stdout.strip()).resolve() != self.root.resolve():
            self._note("This app runs from a folder inside another checkout.")
            return False
        branch = _git(["symbolic-ref", "--quiet", "--short", "HEAD"], self.root).stdout.strip()
        if branch != "main":
            self._note(f"The checkout is on {branch or 'a detached commit'}, not main.")
            return False
        if _git(["remote", "get-url", "origin"], self.root).returncode != 0:
            self._note("The checkout has no origin remote.")
            return False
        return True

    def tick(self) -> FollowStatus:
        """One round: maybe restart, fetch, fast-forward, rebuild. Returns the status."""
        with self._lock:
            status = self.status
            status.enabled = bool(self._enabled())
            if not status.enabled:
                status.eligible = False
                self._note("")
                return status
            status.eligible = self._eligible()
            if not status.eligible:
                return status
            if self._restart_due():
                self._try_restart()
                return status
            status.last_check = time.time()
            fetched = _git_filtered(["fetch", "--quiet", "origin", "main"], self.root)
            if fetched.returncode != 0:
                self._note(f"Fetching main failed: {_last_line(fetched)}")
                return status
            status.head = _git(["rev-parse", "HEAD"], self.root).stdout.strip()
            status.remote = _git(["rev-parse", "origin/main"], self.root).stdout.strip()
            moved_outside = bool(
                status.head and self._handled_head and status.head != self._handled_head
            )
            if moved_outside and not self._adopt_outside_update(status):
                return status  # the reason is noted; the next round looks again
            if status.head and not self._handled_head:
                self._handled_head = status.head
            if not status.head or status.head == status.remote:
                status.blocked_by = []
                self._note("")
                if moved_outside and self._restart_due():
                    self._try_restart()
                return status
            if (
                _git(["merge-base", "--is-ancestor", "HEAD", "origin/main"], self.root).returncode
                != 0
            ):
                self._note("Local main has commits that origin/main does not; it is left as it is.")
                return status
            self._update(status)
            if self._restart_due():
                self._try_restart()
            return status

    def _index_lock(self) -> Path | None:
        git_dir = _git(["rev-parse", "--git-dir"], self.root).stdout.strip()
        return self.root / git_dir / "index.lock" if git_dir else None

    def _locked(self, status: FollowStatus) -> bool:
        """Is the checkout's index locked? Says so, with its age, instead of failing later.

        A lock older than :data:`STALE_LOCK_S` that no running git process can be
        holding was left by a killed command; it is removed here, without a click.
        """
        lock = self._index_lock()
        if lock is None or not lock.exists():
            status.lock_since = 0.0
            status.lock_stale = False
            return False
        try:
            since = lock.stat().st_mtime
        except OSError:  # removed between the check and the read: not locked any more
            return False
        status.lock_since = since
        status.lock_stale = time.time() - since > STALE_LOCK_S
        if status.lock_stale and git_works_in(self.root, self._processes()) is False:
            try:
                lock.unlink()
            except FileNotFoundError:  # gone already: someone else removed it, which is the goal
                pass
            except OSError as exc:
                logger.warning("Follow main: the stale git lock could not be removed: {}", exc)
            else:
                logger.info(
                    "Follow main: removed a stale git lock ({:.0f} min old; no git process "
                    "works in this checkout).",
                    (time.time() - since) / 60,
                )
            if not lock.exists():
                status.lock_since = 0.0
                status.lock_stale = False
                return False
        self._note(
            "A git lock left by a stopped command blocks the update (.git/index.lock)."
            if status.lock_stale
            else "Another git command is working in this checkout; the update waits."
        )
        return True

    def clear_stale_lock(self) -> bool:
        """Remove the checkout's index lock, only while it is older than :data:`STALE_LOCK_S`.

        Called from the person's own click; a lock any younger may belong to a
        command still running and is never touched.
        """
        with self._lock:
            lock = self._index_lock()
            if lock is None or not lock.exists():
                self.status.lock_since = 0.0
                self.status.lock_stale = False
                return True
            if time.time() - lock.stat().st_mtime <= STALE_LOCK_S:
                return False
            lock.unlink()
            logger.info("Follow main: removed the stale git lock at the person's request.")
            self.status.lock_since = 0.0
            self.status.lock_stale = False
            self._note("")
        self.poke()
        return True

    def _adopt_outside_update(self, status: FollowStatus) -> bool:
        """Somebody else moved the checkout: rebuild and restart as for an own update.

        One attempt per commit, exactly like an update the follower makes itself:
        a build that fails is reported and not repeated every minute.
        """
        previous, self._handled_head = self._handled_head, status.head
        listed = _git(["diff", "--name-only", previous, status.head], self.root)
        if listed.returncode != 0:
            # The old commit is gone (a rewritten branch): nothing to compare with.
            logger.info("Follow main: the checkout moved to {} outside the app.", status.head[:10])
            return True
        changed = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
        logger.info(
            "Follow main: the checkout moved to {} outside the app ({} file(s) changed).",
            status.head[:10],
            len(changed),
        )
        status.busy = "update"
        try:
            return self._apply(status, changed)
        finally:
            status.busy = ""

    def _apply(self, status: FollowStatus, changed: list[str]) -> bool:
        """Install, rebuild and plan the restart the changed files call for."""
        frontend = any(path.startswith((f"{FRONTEND}/", f"{DIST}/")) for path in changed)
        # A frontend refresh cannot replace the running window manager or
        # its preload bridge. Adopt shell changes together at the idle boundary.
        backend = any(
            (path.endswith(".py") and not path.startswith(_NOT_APP_CODE))
            or path in _PIP_INPUTS
            or (path.endswith(".js") and path.rpartition("/")[0] == ELECTRON_SHELL)
            for path in changed
        )
        if any(path in _PIP_INPUTS for path in changed) and not self._install_python(
            register=_PACKAGE_FILE in changed
        ):
            return False
        if frontend and not self._build(npm_install=any(path in _NPM_INPUTS for path in changed)):
            return False
        if backend:
            self._compile(changed)
            status.restart_pending = True
        return True

    def _compile(self, changed: list[str]) -> None:
        """Compile the changed modules now, so the restart that loads them does not.

        In another process: compiling holds this interpreter's lock, and the
        app is in use while the update comes in. A failure changes nothing,
        the modules then compile at import as they always did.
        """
        from dodaios.core.bytecode import compile_commands

        files = [
            path
            for path in changed
            if path.endswith(".py")
            and not path.startswith(_NOT_APP_CODE)
            and (self.root / path).is_file()
        ]
        for command in compile_commands(self._python, files):
            compiled = _run(command, self.root, timeout=_COMPILE_TIMEOUT_S)
            if compiled.returncode != 0:
                logger.debug(
                    "Follow main: {} changed module(s) not compiled ahead: {}",
                    len(command) - 4,
                    _last_line(compiled),
                )

    def _update(self, status: FollowStatus) -> None:
        if self._locked(status):
            return
        listed = _git(["diff", "--name-only", "HEAD", "origin/main"], self.root)
        changed = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
        status.busy = "update"
        try:
            if any(path.startswith(f"{DIST}/") for path in changed):
                # The bundle is rebuilt below; a local copy of it must not block the update.
                _git_write(["checkout", "--", DIST], self.root)
                _git_write(["clean", "-fdq", "--", DIST], self.root)
            merged = _git_write(["merge", "--ff-only", "--quiet", "origin/main"], self.root)
            if merged.returncode != 0 and self._recover_interrupted(merged):
                merged = _git_write(["merge", "--ff-only", "--quiet", "origin/main"], self.root)
            if merged.returncode != 0:
                status.blocked_by = _overwritten(merged)
                shown = ", ".join(status.blocked_by[:5]) or _last_line(merged)
                self._note(f"Local changes block the update: {shown}")
                return
            status.blocked_by = []
            status.last_update = time.time()
            status.last_subject = _git(["log", "-1", "--format=%s"], self.root).stdout.strip()
            status.head = _git(["rev-parse", "HEAD"], self.root).stdout.strip()
            self._handled_head = status.head
            logger.info("Follow main: updated to {} ({})", status.head[:10], status.last_subject)
            if not self._apply(status, changed):
                return
            self._note("")
        finally:
            status.busy = ""

    def _recover_interrupted(self, merged: subprocess.CompletedProcess[str]) -> bool:
        """Put back what a killed fast-forward left half done. True = merge again.

        A fast-forward killed mid-write leaves files at the new commit's content
        while ``HEAD`` and the index are still at the old one: they look like local
        edits, new files look untracked, and every later fast-forward is refused. A
        listed file whose content equals its ``origin/main`` blob is such a leftover
        and loses nothing when it is put back: the merge writes that content again.
        If any listed file holds anything else, it is a person's edit and nothing at
        all is touched.
        """
        tracked, untracked = _blocking(merged)
        listed = tracked + untracked
        if not listed or not self._all_at_remote(listed):
            return False
        if tracked:
            restored = _git_write(
                [
                    "--literal-pathspecs",
                    "checkout",
                    "--pathspec-from-file=-",
                    "--pathspec-file-nul",
                    "HEAD",
                ],
                self.root,
                stdin="\0".join(tracked) + "\0",
            )
            if restored.returncode != 0:
                logger.warning(
                    "Follow main: putting back an interrupted update failed: {}",
                    _last_line(restored),
                )
                return False
        for rel in untracked:
            try:
                (self.root / rel).unlink()
            except FileNotFoundError:  # gone already: nothing left to remove
                pass
            except OSError as exc:
                logger.warning("Follow main: could not remove the leftover {}: {}", rel, exc)
                return False
        logger.info(
            "Follow main: {} file(s) an interrupted update had already brought to "
            "origin/main were put back; updating again.",
            len(listed),
        )
        return True

    def _all_at_remote(self, paths: list[str]) -> bool:
        """Does every one of ``paths`` hold exactly its content at ``origin/main``?"""
        local = _git_filtered(
            ["hash-object", "--stdin-paths"], self.root, stdin="\n".join(paths) + "\n"
        )
        remote = _git(
            ["cat-file", "--batch-check=%(objectname) %(objecttype)"],
            self.root,
            stdin="".join(f"origin/main:{path}\n" for path in paths),
        )
        if local.returncode != 0 or remote.returncode != 0:
            return False
        hashes = local.stdout.split()
        blobs = [line.split() for line in remote.stdout.splitlines()]
        if len(hashes) != len(paths) or len(blobs) != len(paths):
            return False
        return all(
            len(blob) == 2 and blob[1] == "blob" and blob[0] == sha
            for sha, blob in zip(hashes, blobs, strict=True)
        )

    def _build(self, *, npm_install: bool) -> bool:
        npm = self._npm or shutil.which("npm")
        if not npm:
            self._note("npm is not installed, so the frontend could not be rebuilt.")
            return False
        folder = self.root / FRONTEND
        if npm_install or not (folder / "node_modules").is_dir():
            self.status.busy = "install"
            installed = _run(
                [npm, "ci", "--no-audit", "--no-fund"], folder, timeout=_INSTALL_TIMEOUT_S
            )
            if installed.returncode != 0:
                self._note(f"Installing the frontend packages failed: {_last_line(installed)}")
                return False
        self.status.busy = "build"
        if self._source_is_checked(folder):
            # The source is exactly what CI type-checked before the commit could
            # land. Checking it again here ran tsc at 2.3 GB resident beside the
            # running app before the bundling even started, on every update,
            # for an answer that is already known. The bundling itself is the
            # higher peak (4.3 GB measured) and is unchanged.
            built = _run(
                [npm, "run", BUNDLE_SCRIPT],
                folder,
                timeout=_BUILD_TIMEOUT_S,
                extra_env={SOURCE_CHECKED_ENV: "1"},
            )
        else:
            built = _run([npm, "run", "build"], folder, timeout=_BUILD_TIMEOUT_S)
        if built.returncode != 0:
            self._note(f"Building the frontend failed: {_last_line(built)}")
            return False
        return True

    def _source_is_checked(self, folder: Path) -> bool:
        """Is the frontend source byte for byte what ``origin/main`` holds?

        Only then may the build skip the type check: a local edit, a file a
        session left behind or a package without the bundle script all take
        the full ``npm run build``, which checks first.
        """
        try:
            import json

            scripts = json.loads((folder / "package.json").read_text(encoding="utf-8")).get(
                "scripts", {}
            )
        except (OSError, ValueError):  # unreadable package file: take the full build
            return False
        if BUNDLE_SCRIPT not in scripts:
            return False
        dirty = _git(["status", "--porcelain", "--untracked-files=all", "--", FRONTEND], self.root)
        return dirty.returncode == 0 and not dirty.stdout.strip()

    def _install_python(self, *, register: bool = False) -> bool:
        """Install the requirements; with ``register``, also re-register the package.

        The app reads its tools and other plugins from the installed package's
        entry points, not from ``pyproject.toml``. A new entry point is only seen
        after the checkout is installed again, so a changed package file also
        runs ``pip install --no-deps -e .`` (no dependency is touched by it).
        """
        self.status.busy = "install"
        installed = _run(
            [self._python, "-m", "pip", "install", "--quiet", "-r", "requirements.txt"],
            self.root,
            timeout=_INSTALL_TIMEOUT_S,
        )
        if installed.returncode != 0:
            self._note(f"Installing the Python packages failed: {_last_line(installed)}")
            return False
        # An isolated build would fetch its tools from PyPI without a hash.
        steps = (
            ["-r", "install/requirements-bootstrap.txt"],
            ["--no-deps", "--no-build-isolation", "-e", "."],
        )
        for step in steps if register else ():
            registered = _run(
                [self._python, "-m", "pip", "install", "--quiet", *step],
                self.root,
                timeout=_INSTALL_TIMEOUT_S,
            )
            if registered.returncode != 0:
                self._note(f"Registering the app's plugins failed: {_last_line(registered)}")
                return False
        return True

    def _restart_due(self) -> bool:
        """A restart is pending, nothing would be lost, and the app has run long enough."""
        status = self.status
        if not status.restart_pending:
            status.restart_not_before = 0.0
            return False
        try:
            gap = max(0.0, float(self._restart_gap_s()))
        except (OSError, ValueError, TypeError) as exc:
            # An unreadable setting must not hold new code back.
            logger.debug("Follow main: the restart gap could not be read: {}", exc)
            gap = 0.0
        wait = self._running_since + gap - self._clock()
        if wait > 0:
            # Epoch seconds, for the status a window shows.
            status.restart_not_before = time.time() + wait
            return False
        status.restart_not_before = 0.0
        return bool(self._idle())

    def _try_restart(self) -> None:
        if self._restart():
            logger.info("Follow main: restarting to load the new code.")
            self.status.restart_pending = False
        else:
            self._note("The new code needs a restart, and this app cannot restart itself.")


# ------------------------------------------------------------------ the app's one follower

_follower: MainFollower | None = None


def get_follower() -> MainFollower | None:
    return _follower


def start_follower(
    *,
    enabled: Callable[[], bool],
    idle: Callable[[], bool],
    restart: Callable[[], bool],
    restart_gap_s: Callable[[], float] = lambda: 0.0,
) -> MainFollower | None:
    """Start the app's follower once; only the instance that owns the ambient duties follows."""
    global _follower
    if _follower is not None:
        return _follower
    from dodaios.core.instance import current_instance

    if not current_instance().owns_ambient_duties:
        return None
    _follower = MainFollower(
        package_root(), enabled=enabled, idle=idle, restart=restart, restart_gap_s=restart_gap_s
    )
    _follower.start()
    return _follower
