"""Three FIFO agent leases and one dedicated, user-controlled review lease."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts import merge_consent
from scripts.previews import desk, runtime, screens
from scripts.previews.repository import Repository, command

LOG = logging.getLogger(__name__)
AGENTS = 3


def identity(number: int, sha: str) -> str:
    if number < 1 or not re.fullmatch("[a-f0-9]{40}", sha):
        raise ValueError("invalid")
    return f"{number}-{sha}"


def size(facts: dict) -> list[int]:
    """Files changed, lines added and lines removed, as GitHub counts them."""
    return [int(facts.get(name) or 0) for name in ("changed_files", "additions", "deletions")]


def save(path: Path, data: dict) -> None:
    temp = path.with_suffix("." + uuid.uuid4().hex)
    temp.write_text(json.dumps(data), encoding="utf-8")
    temp.replace(path)


class Pool:
    def __init__(self, repo: Repository, root: Path):
        self.repo, self.root = repo, root
        root.mkdir(parents=True, exist_ok=True)
        self.file = root / "reviews.json"
        self.lock = threading.RLock()
        self.rows = json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {}
        self.jobs: dict[str, dict] = {}
        self.taken: set[int] = set()
        self.refreshing = threading.Lock()
        self.refreshed = 0.0
        self.queues = [ThreadPoolExecutor(AGENTS), ThreadPoolExecutor(1)]

    def register(self, number: int, head: str, agent: str, view: str) -> str:
        key = identity(number, head)
        facts = self.repo.facts(number, head)
        ui = self.repo.ui_change(number)
        if not re.fullmatch("[a-z0-9-]{1,48}", view):
            raise ValueError("invalid")
        with self.lock:
            for other, row in self.rows.items():
                if row["number"] == number and key != other:
                    row["stage"] = "stale"
            record = self.rows.setdefault(
                key,
                dict(
                    number=number,
                    head=head,
                    stage="checking",
                    agent=agent.strip()[:70] or facts["head"]["ref"],
                    view=view,
                    title=facts["title"][:160],
                    feedback="",
                    evidence="",
                    branch=facts["head"]["ref"],
                ),
            )
            record.update(title=facts["title"][:160], ui=ui, size=size(facts))
            if record["stage"] == "stale":
                record.update(stage="checking", evidence="", accepted=False, photos=[])
            save(self.file, self.rows)
        return key

    def checked(self, key: str) -> None:
        row = self.rows[key]
        self.repo.verify(row["number"], row["head"])
        with self.lock:
            if row["stage"] in {"checking", "failed", "verified"}:
                row["stage"] = "ready" if row["evidence"] or not row["ui"] else "verified"
            save(self.file, self.rows)

    def complete(
        self, key: str, notes: str, photos: list[dict] | None = None, *, browser_proof: bool = False
    ) -> None:
        with self.lock:
            job = self.jobs.get(key)
            if len(notes.strip()) < 4 or (
                not browser_proof and (not job or job["state"] != "running")
            ):
                raise ValueError("missing")
            row = self.rows[key]
            if row["stage"] in {"stale", "closed", "approved"}:
                raise ValueError("changed")
            screens.validate(self.root, key, photos or [], row["ui"] or browser_proof)
            row.update(photos=photos or [], accepted=False)
            row["evidence"] = notes.strip()[:900]
            if row["stage"] == "verified":
                row["stage"] = "ready"
            save(self.file, self.rows)
            if job and not browser_proof:
                job["cancel"].set()

    def launch(self, keys: list[str], personal: bool, *, mode: str) -> str:
        if mode not in ("browser", "desktop"):
            raise ValueError("explicit")
        if mode == "desktop" and not runtime.desktop_available():
            raise ValueError("display")
        if (
            not keys
            or len(keys) > 5
            or len(set(keys)) != len(keys)
            or (not personal and len(keys) != 1)
        ):
            raise ValueError("invalid")
        with self.lock:
            items = [dict(self.rows[k]) for k in keys]
            if any(row["stage"] in {"closed", "approved", "stale"} for row in items):
                raise ValueError("changed")
            if personal and any(row["stage"] != "ready" for row in items):
                raise ValueError("checks")
            name = "personal" if personal else keys[0]
            old = self.jobs.get(name)
            if old and old["state"] not in {"error", "stopped"}:
                if old["keys"] != keys or old["mode"] != mode:
                    raise ValueError("busy")
                return old["id"]
            job = dict(
                id=uuid.uuid4().hex,
                keys=list(keys),
                mode=mode,
                state="queued",
                url="",
                slot=None,
                opened=False,
                cancel=threading.Event(),
                error="",
            )
            self.jobs[name] = job
            self.queues[int(personal)].submit(self._run, job, items, personal)
            return job["id"]

    def _run(self, job: dict, items: list[dict], personal: bool) -> None:
        proc = None
        with self.lock:
            slot = 0 if personal else min(set(range(1, AGENTS + 1)) - self.taken)
            self.taken.add(slot)
            job.update(slot=slot, state="starting")
        try:
            if job["cancel"].is_set():
                return
            if personal:
                for row in items:
                    self.repo.verify(row["number"], row["head"])
            profile = self.root / "profiles" / job["id"]
            proc, url = runtime.boot(
                self.repo, items, profile, slot, job["cancel"], mode=job["mode"]
            )
            with self.lock:
                desktop = "--instance" in getattr(proc, "args", [])
                job.update(
                    state="running",
                    url="" if desktop else url + "?view=" + items[0]["view"],
                    origin=url,
                    desktop=desktop,
                    opened=desktop and personal,
                )
            deadline = time.monotonic() + 1800
            while not job["cancel"].wait(1):
                if proc.poll() is not None:
                    if proc.returncode == 0:
                        break
                    raise RuntimeError("exited")
                if not personal and time.monotonic() >= deadline:
                    break
        except Exception as exc:
            if not job["cancel"].is_set():
                LOG.exception("Preview failed in slot %s", slot)
                job["error"] = str(exc) if isinstance(exc, ValueError) else "failed"
        finally:
            try:
                if proc is not None:
                    runtime.stop(proc)
            finally:
                with self.lock:
                    self.taken.remove(slot)
                    job.update(state="error" if job["error"] else "stopped", url="", slot=None)

    def snapshot(self) -> dict:
        with self.lock:
            return dict(
                repo=self.repo.slug,
                rows={k: dict(r) for k, r in self.rows.items()},
                jobs={
                    k: {field: v for field, v in j.items() if field != "cancel"}
                    for k, j in self.jobs.items()
                },
            )

    def personal(self, key: str, session: str) -> dict:
        job = self.jobs.get("personal")
        if not job or job["id"] != session or job["keys"] != [key] or job["state"] != "running":
            raise ValueError("missing")
        if self.rows[key]["stage"] != "ready" or job["cancel"].is_set():
            raise ValueError("changed")
        return job

    def action(self, action: str, key: str, session: str, body: str = "") -> dict:
        with self.lock:
            if action == "stop":
                job = self.jobs[key]
                if job["id"] != session:
                    raise ValueError("changed")
                job["cancel"].set()
                return {}
            row = self.rows[key]
            if action == "open":
                job = self.personal(key, session)
                job["opened"] = True
                return dict(url=job["url"])
            if action == "accept":
                job = self.personal(key, session)
                if not job["opened"] or body != row["head"] or job["cancel"].is_set():
                    raise ValueError("missing")
                screens.validate(self.root, key, row.get("photos", []), row.get("ui", True))
                row["accepted"] = True
                save(self.file, self.rows)
                return {}
            if action == "approve":
                job = self.personal(key, session)
                if not job["opened"] or body != row["head"] or not row.get("accepted"):
                    raise ValueError("missing")
            elif action == "merge":
                # The person's own click approves exactly this commit. submit() still
                # demands green checks and the agent's evidence for the same head.
                if row["stage"] != "ready" or body != row["head"]:
                    raise ValueError("changed")
            elif action == "feedback":
                if row["stage"] not in {"ready", "verified", "feedback"}:
                    raise ValueError("changed")
                if not body.strip():
                    raise ValueError("invalid")
                merge_consent.revoke(self.repo.path / ".git", self.repo.slug, row["number"])
                row.update(stage="feedback", feedback=body.strip()[:1600], accepted=False)
                save(self.file, self.rows)
                return {}
            elif action != "discard":
                raise ValueError("invalid")
            if row["stage"] in {"closed", "approved", "stale", "submitting"}:
                raise ValueError("changed")
            previous = row["stage"]
            row["stage"] = "submitting"
        try:
            self.submit(row, action)
        except Exception:
            with self.lock:
                if row["stage"] == "submitting":
                    row["stage"] = previous
            raise
        with self.lock:
            row["stage"] = "closed" if action == "discard" else "approved"
            save(self.file, self.rows)
            for job in self.jobs.values():
                if key in job["keys"]:
                    job["cancel"].set()
        return {}

    def attribute(self, key: str, spacing: float = 600) -> list[dict]:
        """Ask the person's app which coding threads opened this PR; keep its answer.

        An empty answer is asked again later: the app records a PR after its thread opened it.
        """
        row = self.rows[key]
        if not row.get("by") and time.time() - row.get("asked", 0) >= spacing:
            found = desk.agents(self.repo.path, self.repo.slug, row["number"])
            with self.lock:
                row.update(by=found, asked=time.time())
                save(self.file, self.rows)
        return row.get("by") or []

    def describe(self, key: str, facts: dict) -> None:
        """Keep an open row's title, size and agent current."""
        with self.lock:
            row = self.rows[key]
            fresh = dict(title=facts["title"][:160], size=size(facts))
            if any(row.get(name) != value for name, value in fresh.items()):
                row.update(fresh)
                save(self.file, self.rows)
        try:
            self.attribute(key)
        except ValueError:
            LOG.info("The app did not name an agent for PR %s", facts.get("number"))

    def refresh(self, spacing: float = 0) -> None:
        """Follow GitHub: a merge or close made anywhere else leaves the open list."""
        # One pass at a time: two passes would race on the same fast-forward.
        if not self.refreshing.acquire(blocking=False):
            return
        try:
            if time.monotonic() - self.refreshed >= spacing:
                self.refreshed = time.monotonic()
                self._refresh()
        finally:
            self.refreshing.release()

    def _refresh(self) -> None:
        """Observe external pushes and track the merge without touching open previews."""
        for key, row in self.snapshot()["rows"].items():
            if row["stage"] in {"closed", "stale", "merged", "submitting", "blocked"}:
                continue
            try:
                facts = self.repo.read(["api", f"repos/{self.repo.slug}/pulls/{row['number']}"])
                if facts["head"]["sha"] != row["head"]:
                    stage = "stale"
                elif facts["merged"]:
                    stage = self.follow_main(facts["merge_commit_sha"])
                elif facts["state"] != "open":
                    stage = "closed"
                else:
                    self.describe(key, facts)
                    continue
                with self.lock:
                    if self.rows[key]["stage"] == row["stage"]:
                        self.rows[key].update(
                            stage=stage, accepted=False, merged=bool(facts["merged"])
                        )
                        save(self.file, self.rows)
            except Exception:
                LOG.exception("Cannot refresh PR %s", row["number"])

    def follow_main(self, sha: str) -> str:
        from scripts import agent_done_gate as gate

        root = self.repo.path
        ctx = gate.Ctx(cwd=root, repo=self.repo.slug, config=gate.load_config(root))
        state, _ = gate.main_ci_state(ctx, sha)
        if state != "success":
            return "syncing" if state == "pending" else "failed"
        if command(root, "git", "branch", "--show-current") != "main":
            return "blocked"
        tip = command(root, "git", "rev-parse", "origin/main")
        if tip != sha and gate.main_ci_state(ctx, tip)[0] != "success":
            return "syncing"
        command(root, "git", "merge-base", "--is-ancestor", sha, tip)
        command(root, "git", "merge-base", "--is-ancestor", "HEAD", "origin/main")
        if command(root, "git", "diff", "--cached", "--name-only"):
            return "blocked"
        # Git refuses colliding edits or untracked paths. Never clean, stash or reset.
        try:
            command(root, "git", "merge", "--ff-only", "--no-overwrite-ignore", tip)
        except RuntimeError:
            LOG.exception("Fast-forward blocked; preserve the checkout")
            return "blocked"
        return "merged"

    def submit(self, row: dict, action: str) -> None:
        number, head = row["number"], row["head"]
        if action == "discard":
            self.repo.facts(number, head)
            merge_consent.revoke(self.repo.path / ".git", self.repo.slug, number)
            command(self.repo.path, "gh", "pr", "close", str(number))
            return
        screens.validate(
            self.root, identity(number, head), row.get("photos", []), row.get("ui", True)
        )
        facts = self.repo.verify(number, head)
        from scripts.ci.agent_integrate import OPT_OUT_LABELS

        if {v["name"] for v in facts.get("labels", [])} & OPT_OUT_LABELS:
            raise ValueError("checks")
        if row.get("ui", True) and (
            not row["evidence"] or f"Dev-UI: {head} " not in (facts.get("body") or "")
        ):
            raise ValueError("missing")
        merge_consent.grant(
            self.repo.path / ".git", self.repo.slug, number, facts["head"]["ref"], head, "review"
        )
        if facts["draft"]:
            command(self.repo.path, "gh", "pr", "ready", str(number))
        self.repo.facts(number, head)
        command(
            self.repo.path,
            "gh",
            "pr",
            "merge",
            str(number),
            "--auto",
            "--squash",
            "--match-head-commit",
            head,
        )
