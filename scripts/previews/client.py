"""Commands used by agents. Personal acceptance is only recorded by the review UI."""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from scripts import dev_preview
from scripts.previews import center, runtime, screens
from scripts.previews.pool import identity
from scripts.previews.repository import Repository, command


def register(number: int, head: str, agent: str = "", view: str = "chats") -> str:
    root = dev_preview.main_checkout(Path.cwd())
    center.ensure(root)
    key = center.request(dict(action="register", number=number, head=head, agent=agent, view=view))[
        "key"
    ]
    print(f"Review · #{number} · {head[:10]} · {center.URL}/#{key}", flush=True)
    return key


def start(key: str, mode: str) -> None:
    result = center.request(dict(action="start", key=key, mode=mode))
    last = None
    while True:
        job = center.request(dict(action="status", key=key))["job"]
        if job["id"] != result["id"] or job["state"] in {"stopped", "error"}:
            raise RuntimeError(job["error"] or "Preview stopped")
        if job["state"] == "running":
            if job.get("desktop"):
                print(f"Dodaios Dev · {key} · Agent {job['slot']}", flush=True)
            else:
                print(f"Browser · {key} · {job['url']}", flush=True)
            return
        if last != job["state"]:
            print(f"Preview {job['state']}", flush=True)
            last = job["state"]
        time.sleep(3)


def tested(
    repo: Repository,
    number: int,
    head: str,
    notes: str,
    files: list[list[str]],
    *,
    browser_proof: bool = False,
) -> None:
    notes = " ".join(notes.split())[:900]
    key = identity(number, head)
    job = center.request(dict(action="status", key=key))["job"]
    if len(notes) < 4 or (not browser_proof and (job or {}).get("state") != "running"):
        raise ValueError("Record a running preview or use --browser-proof for your browser test.")
    if browser_proof:
        if len(files) < 2:
            raise ValueError("Review at least two screenshots of this browser test.")
        notes = "Browser: " + notes
    facts = repo.facts(number, head)
    photos = screens.attach(repo.path, key, files)
    root = runtime.cache_root(repo.path)
    screens.validate(root, key, photos, repo.ui_change(number))
    evidence = f"Dev-UI: {head} {notes}"
    body = facts.get("body") or ""
    if evidence not in body.splitlines():
        command(
            repo.path, "gh", "pr", "edit", str(number), "--body", body.rstrip() + "\n\n" + evidence
        )
    data = center.request(
        dict(action="tested", key=key, notes=notes, photos=photos, browser_proof=browser_proof)
    )
    print(f"{data['row']['stage']} · {center.URL}/#{key}")


def cli(args: argparse.Namespace) -> int:
    root = dev_preview.main_checkout(Path.cwd())
    center.ensure(root)
    if args.center:
        print(center.URL + "/")
        return 0
    repo = Repository(root)
    number = int(args.target)
    head = args.head or command(Path.cwd(), "git", "rev-parse", "HEAD")
    key = identity(number, head)
    if args.capture:
        job = center.request(dict(action="status", key=key))["job"]
        if not job and args.capture != "review-center":
            raise ValueError("No current preview")
        screens.capture(repo.path, key, job or {}, args.capture)
    elif args.tested:
        tested(repo, number, head, args.tested, args.screenshot, browser_proof=args.browser_proof)
    elif args.stop:
        job = center.request(dict(action="status", key=key))["job"]
        if job:
            center.request(dict(action="stop", key=key, id=job["id"]))
    elif args.status:
        data = center.request(dict(action="status", key=key))
        print(data)
    else:
        if command(Path.cwd(), "git", "rev-parse", "HEAD") != head:
            raise ValueError("Start an agent preview from the matching worktree.")
        register(number, head, args.agent or os.environ.get("JARVIS_PREVIEW_AGENT", ""), args.view)
        if args.browser or args.desktop:
            start(key, "desktop" if args.desktop else "browser")
    return 0
