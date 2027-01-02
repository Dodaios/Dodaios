"""Read the current PR's checks, independent of merge approval.

Use workflow identity and check suite IDs. A check name alone can belong to
a dispatch, a previous run, or a different app. The PR event can attach
checks to its head or to its temporary merge commit. Never use another SHA.
"""

from __future__ import annotations

import fnmatch
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

Read = Callable[[list[str]], object]
CI = ".github/workflows/ci.yml"
CODEQL = ".github/workflows/codeql.yml"
CODEQL_DYNAMIC = "dynamic/github-code-scanning/codeql"
CODEQL_PATHS = {CODEQL, CODEQL_DYNAMIC}
CORE = {"detect lanes", "static gates", "zizmor (workflow audit)", "CI gate"}
# Each path-filtered workflow has only unconditional jobs, including matrix legs.
FILTERED = {"app-zoom-input.yml": 3, "appshot-cross-os.yml": 5, "native-crypto-wheels.yml": 2}
WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


@dataclass(frozen=True)
class Result:
    state: str
    reason: str
    base_sha: str = ""


class Unverified(Exception):
    """The API could not substantiate a complete answer."""


def _read(read: Read, endpoint: str) -> dict:
    response = read(["api", endpoint])
    if not isinstance(response, dict) or "message" in response:
        raise Unverified(f"Cannot read {endpoint.split('?')[0]}")
    return response


def _pages(read: Read, endpoint: str, key: str = "") -> list[dict]:
    sep = "&" if "?" in endpoint else "?"
    result: list[dict] = []
    for page in range(1, 31):
        data = read(["api", f"{endpoint}{sep}per_page=100&page={page}"])
        rows = data.get(key) if key and isinstance(data, dict) else data
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise Unverified(f"Incomplete response from {endpoint}")
        result.extend(rows)
        if key:
            total = data["total_count"]
            if len(result) == total:
                return result
        elif len(rows) < 100:
            return result
        if len(rows) < 100:
            break
    raise Unverified(f"Truncated response from {endpoint}")


def _paths(workflow: str) -> list[str]:
    """Read the repository's simple positive pull_request path lists without PyYAML."""
    lines = (WORKFLOWS / workflow).read_text(encoding="utf-8").splitlines()
    start = lines.index("  pull_request:")
    paths = lines.index("    paths:", start)
    patterns = []
    for line in lines[paths + 1 :]:
        if not line.startswith("      - "):
            break
        patterns.append(line[8:].strip("\"'"))
    if not patterns or any(p.startswith("!") for p in patterns):
        raise Unverified(f"Unknown pull_request path policy for {workflow}")
    return patterns


def _expected(files: list[dict]) -> dict[str, int]:
    paths = {f["filename"] for f in files}
    paths.update(f["previous_filename"] for f in files if "previous_filename" in f)
    codeql = CODEQL if (WORKFLOWS / "codeql.yml").exists() else CODEQL_DYNAMIC
    expected = {CI: len(CORE), codeql: 1}
    for workflow, count in FILTERED.items():
        if any(fnmatch.fnmatchcase(p, pat) for pat in _paths(workflow) for p in paths):
            expected[f".github/workflows/{workflow}"] = count
    return expected


def _belongs(run: dict, repo: str, number: int, head: str) -> bool:
    if (run.get("head_repository") or {}).get("full_name", "").lower() != repo.lower():
        return False
    if run["path"] == CODEQL_DYNAMIC:
        return run["event"] == "dynamic" and run["head_branch"] == f"refs/pull/{number}/head"
    return run["event"] == "pull_request" and any(
        p["number"] == number and p["head"]["sha"] == head for p in run["pull_requests"]
    )


def _workflows(
    read: Read, root: str, repo: str, number: int, head: str, shas: set[str]
) -> tuple[dict[str, dict], set[int], dict[int, dict]]:
    latest: dict[str, dict] = {}
    superseded: set[int] = set()
    supplemental: dict[int, dict] = {}
    for sha in shas:
        for run in _pages(read, f"{root}/actions/runs?head_sha={sha}", "workflow_runs"):
            if run["head_sha"] != sha:
                continue
            if (
                sha == head
                and run["event"] == "workflow_dispatch"
                and run["path"] == CI
                and (run.get("head_repository") or {}).get("full_name", "").lower() == repo.lower()
            ):
                supplemental[run["check_suite_id"]] = run
            if not _belongs(run, repo, number, head):
                continue
            path = run["path"]
            if path in latest:
                run, old = sorted((run, latest[path]), key=lambda r: r["id"], reverse=True)
                superseded.add(old["check_suite_id"])
            latest[path] = run
    return latest, superseded, supplemental


def _contexts(
    read: Read, root: str, shas: set[str], superseded: set[int], supplemental: set[int]
) -> list[dict]:
    contexts = []
    for sha in shas:
        prefix = f"{root}/commits/{sha}"
        # GitHub's latest filter selects the current attempt within each suite.
        for check in _pages(read, f"{prefix}/check-runs?filter=latest", "check_runs"):
            if check["head_sha"] != sha:
                raise Unverified("GitHub returned checks for a different revision")
            suite = check["check_suite"]["id"]
            if suite in superseded:
                continue
            # A manual platform matrix shares the commit, but cannot supply
            # PR evidence. Dependency review only runs on pull_request.
            if (
                suite in supplemental
                and check["app"]["slug"] == "github-actions"
                and check["status"] == "completed"
            ):
                if check["conclusion"] == "success":
                    continue
                if check["conclusion"] == "skipped" and check["name"] not in CORE - {
                    "dependency review"
                }:
                    continue
            contexts.append(check)
        for status in _pages(read, f"{prefix}/status", "statuses"):
            state = status["state"]
            contexts.append(
                {
                    "name": status["context"],
                    "status": "pending" if state == "pending" else "completed",
                    "conclusion": state,
                    "app": {"slug": "commit-status"},
                    "check_suite": {"id": None},
                }
            )
    return contexts


def _evaluate(
    runs: dict[str, dict],
    contexts: list[dict],
    expected: dict[str, int],
    required: set[str],
    number: int,
    head: str,
) -> Result:
    missing = set(expected) - runs.keys()
    pending: set[str] = set()
    failed: set[str] = set()
    passed: set[str] = set()
    jobs: dict[int, set[str]] = {}
    aggregate = False
    for path, run in runs.items():
        if run["status"] != "completed":
            pending.add(path)
        elif run["conclusion"] != "success":
            failed.add(f"{path} ({run['conclusion']}, run {run['id']})")
    for item in contexts:
        name, app = item["name"], item["app"]["slug"]
        suite = item["check_suite"]["id"]
        result = item.get("conclusion")
        if item["status"] != "completed":
            pending.add(name)
        elif result == "success":
            passed.add(name)
            if app == "github-actions":
                jobs.setdefault(suite, set()).add(name)
            if name == "CodeQL" and app == "github-advanced-security":
                # The aggregate is published separately from Analyze, often
                # before the last language finishes uploading its results.
                scan = runs.get(CODEQL) or runs.get(CODEQL_DYNAMIC)
                if scan:
                    links = item.get("pull_requests") or []
                    since = (
                        scan["run_started_at"]
                        if scan.get("run_attempt", 1) > 1
                        else scan["created_at"]
                    )
                    if item["started_at"] >= since and any(
                        p["number"] == number and p["head"]["sha"] == head for p in links
                    ):
                        aggregate = True
        elif result == "skipped" and name not in required:
            # The gate enforces selected lanes. The runner provider also
            # registers an optional proof placeholder on hosted runners.
            if (app, name) == ("blacksmith-sh", "Proof"):
                continue
            if app == "github-actions" and suite == runs.get(CI, {}).get("check_suite_id"):
                if name not in CORE:
                    continue
            failed.add(f"{name} (skipped)")
        else:
            failed.add(f"{name} ({result})")
    if failed:
        return Result("failed", "GitHub checks failed: " + ", ".join(sorted(failed)))
    if pending:
        return Result("pending", "GitHub running: " + ", ".join(sorted(pending)[:6]))
    for path, run in runs.items():
        names = jobs.get(run["check_suite_id"], set())
        if len(names) < expected.get(path, 1):
            missing.add(path)
        if path == CI:
            missing.update(CORE - names)
        if path in CODEQL_PATHS and not any(n.lower().startswith("analyze (") for n in names):
            missing.add("CodeQL analysis")
    if not aggregate:
        missing.add("CodeQL aggregate")
    missing.update(required - passed)
    if missing:
        return Result("pending", "Missing checks: " + ", ".join(sorted(missing)))
    return Result("green", f"{len(passed)} successful checks including CI gate and CodeQL")


def inspect_pr(
    read: Read, repo: str, number: int, head: str, *, required: Iterable[str] = ()
) -> Result:
    """One bounded observation. No event is triggered by checking the PR."""
    root = f"repos/{repo}"
    endpoint = f"{root}/pulls/{number}"
    try:
        pr = _read(read, endpoint)
        if (
            not head
            or pr["head"]["sha"] != head
            or pr["state"] != "open"
            or pr["base"]["ref"] != "main"
            or pr["head"]["repo"]["full_name"].lower() != repo.lower()
        ):
            return Result("failed", f"PR #{number} is not the expected open same-repository head")
        if pr["mergeable"] is False:
            return Result("failed", f"PR #{number} conflicts with main")
        merge = pr.get("merge_commit_sha")
        if not merge or pr["mergeable"] is not True:
            return Result("pending", "GitHub is computing the test merge")
        shas = {head, merge}
        runs, old, supplemental = _workflows(read, root, repo, number, head, shas)
        # Keep the long-running phase cheap. A workflow run registers before
        # its final gate job. No handoff can occur while it is active.
        active = [p for p, r in runs.items() if r["status"] != "completed"]
        if active:
            return Result("pending", "GitHub running: " + ", ".join(sorted(active)))
        # A dispatch registers skipped PR-only jobs before its matrix finishes.
        # Wait for the workflow itself even if no job has registered yet.
        for run in supplemental.values():
            if run["status"] == "completed" and run["conclusion"] != "success":
                return Result("failed", f"Supplemental CI {run['id']} ({run['conclusion']})")
        contexts = _contexts(read, root, shas, old, set(supplemental))
        files = _pages(read, f"{endpoint}/files")
        if len(files) != pr["changed_files"]:
            raise Unverified("GitHub did not return every changed path")
        result = _evaluate(runs, contexts, _expected(files), set(required), number, head)
        if result.state != "green":
            return result
        if any(run["status"] != "completed" for run in supplemental.values()):
            return Result("pending", "Supplemental CI is running")
        # A PR's base.sha can lag behind the actual branch tip. Read the
        # live ref and fence the observation against a concurrent push.
        base = _read(read, f"{root}/git/ref/heads/main")["object"]["sha"]
        current = _read(read, endpoint)
        if current["state"] != "open" or current["head"]["sha"] != head:
            return Result("failed", f"PR #{number} changed while checking {head[:12]}")
        if current["merge_commit_sha"] != merge or current["mergeable"] is not True:
            return Result("pending", "Test merge changed during verification")
        if not base:
            raise Unverified("GitHub returned no main revision")
        return Result("green", result.reason, base)
    except (Unverified, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return Result("unavailable", f"GitHub evidence unavailable: {exc}")


def wait_for_checks(
    observe: Callable[[], Result],
    *,
    budget: float = 10800,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Result:
    """Wait for registration and completion, never dispatch or rerun a job."""
    deadline = clock() + budget
    previous = ""
    consecutive = 0
    while True:
        result = observe()
        if result.reason != previous:
            print(result.reason, flush=True)
            consecutive = 0
            previous = result.reason
        consecutive += 1
        if result.state in {"failed", "green"}:
            return result
        # Give delayed checks time to register, but don't wait three hours
        # on missing permissions, old draft-only runs or absent workflows.
        if (result.state == "unavailable" and consecutive >= 3) or (
            result.reason.startswith("Missing checks:") and consecutive >= 7
        ):
            return result
        remaining = deadline - clock()
        if remaining <= 0:
            return Result("pending", f"CI wait budget reached. {result.reason}")
        sleep(min(remaining, 15 if consecutive == 1 else 60))
