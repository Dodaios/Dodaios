"""Attribute PRs to the threads that opened or published them, never to mere readers."""

import json
import re
from datetime import UTC, datetime

import pytest

from dodaios.agentic_ide import github_link, github_status
from dodaios.agentic_ide import session_branches as branches
from dodaios.agentic_ide import session_pull_requests as pulls
from tests.unit.agentic_ide.test_session_calls import CREATE, RECORDED

REPO = "owner/project"


def address(number, repo=REPO):
    return f"https://github.com/{repo}/pull/{number}"


def call(output, at, until, *, command="./ship.sh", tool="Bash", error=False, identity="call"):
    return [
        {
            "kind": "tool_call",
            "ts_ms": at * 1000,
            "payload": {"call_id": identity, "name": tool, "input": {"command": command}},
        },
        {
            "kind": "tool_result",
            "ts_ms": until * 1000,
            "payload": {"call_id": identity, "output": output, "is_error": error},
        },
    ]


def answer(text, at, until, *calls):
    return [
        {"kind": "turn_started", "ts_ms": at * 1000, "payload": {}},
        *calls,
        {"kind": "assistant_text", "ts_ms": until * 1000, "payload": {"text": text}},
        {"kind": "turn_finished", "ts_ms": until * 1000, "payload": {}},
    ]


class GitHub:
    """GitHub with a fixed set of pull requests: ``(repo, number) -> when opened``."""

    def __init__(self, opened):
        self.opened = opened
        self.state = "OPEN"
        self.lookups = 0
        self.reads = 0
        self.down = False

    def graphql(self, _token, query, variables=None):
        if self.down:
            raise github_link.GitHubError("GitHub could not be reached.")
        if variables:
            self.reads += 1
            repo = f"{variables['owner']}/{variables['name']}"
            return {"data": {"repository": {"pullRequest": self._full(repo, variables["number"])}}}
        self.lookups += 1
        asked = re.findall(
            r'(r\d+): repository\(owner: "([^"]+)", name: "([^"]+)"\) '
            r"\{ pullRequest\(number: (\d+)\)",
            query,
        )
        return {
            "data": {
                alias: {"pullRequest": self._brief(f"{owner}/{name}", int(number))}
                for alias, owner, name, number in asked
            }
        }

    def _brief(self, repo, number):
        at = self.opened.get((repo, number))
        if at is None:
            return None
        stamp = datetime.fromtimestamp(at, UTC).isoformat().replace("+00:00", "Z")
        return {
            "url": address(number, repo),
            "createdAt": stamp,
            "headRefName": f"topic-{number}",
            "headRepository": {"nameWithOwner": repo},
        }

    def _full(self, repo, number):
        return {
            "number": number,
            "url": address(number, repo),
            "state": self.state,
            "title": f"Change {number}",
            "headRefName": f"topic-{number}",
            "additions": 3,
            "deletions": 1,
        }


@pytest.fixture
def github(monkeypatch):
    pulls._known.clear()
    branches._cache.clear()
    github_status._pull_slot.cache_clear()
    github_status._changed.clear()
    fake = GitHub({(REPO, 7): 1005})
    monkeypatch.setattr(github_link, "graphql", fake.graphql)
    monkeypatch.setattr(github_link, "credential", lambda: github_link.Credential("token", "gh"))
    return fake


def opened(events, **kwargs):
    (found,) = pulls.opened("token", [pulls.mentions(events, **kwargs)])
    return [(pull.repo, pull.number) for pull in found]


# ------------------------------------------------- what makes one the session's


def test_the_call_that_printed_it_was_running_when_it_was_opened(github):
    assert opened(call(f"pushed\n{address(7)}\n", 1000, 1010)) == [(REPO, 7)]


def test_one_that_was_there_before_the_call_is_somebody_else_s(github):
    assert opened(call(address(7), 1100, 1110, command="gh pr view 7 --json url")) == []


LAND = "python -u scripts/agent_land.py"
UPDATE = (
    "== 4/4 push PR for CI\r\n"
    "To https://github.com/owner/project.git\r\n"
    "   1234abcd..abcde123  HEAD -> topic-7\r\n\r\n"
    "Draft PR #7 updated (GitHub CI runs on drafts).\r\n"
)


@pytest.mark.parametrize("runner", RECORDED)
def test_shared_tool_contract_recovers_a_later_threads_push_without_a_folder(github, runner):
    tool, fields = RECORDED[runner]
    events = call(UPDATE, 1100, 1110, tool=tool)
    events[0]["payload"]["input"] = json.loads(json.dumps(fields).replace(CREATE, LAND))
    github.state = "MERGED"
    saved = []
    record = branches.PaneBranchRecord(
        "thread", "later", "", events=lambda: events, on_prs=saved.extend
    )
    shown = github_status.statuses([record])["thread"]
    assert shown["owned"] and shown["published"] and shown["state"] == "merged"
    assert [row["number"] for row in saved] == [7]
    assert not pulls.mentions(events)[0].covers(1005)


def test_update_and_original_link_survive_combining_records_without_duplicates(github):
    link = call(address(7), 1150, 1160, command="gh pr view 7")
    push = call(
        UPDATE.replace("https://github.com/", "git@github.com:"),
        1100,
        1110,
        command=LAND,
        error=True,
    )
    combined = pulls.combine_evidence([pulls.extract_evidence(part) for part in (link, push, push)])
    assert [(pr.repo, pr.number) for pr in pulls.opened("token", [combined])[0]] == [(REPO, 7)]
    assert opened(push, not_before=1120) == []


@pytest.mark.parametrize(
    "command,output",
    [
        ("cat land.log", UPDATE),
        ("cat scripts/agent_land.py", UPDATE),
        (LAND + " --resume", UPDATE),
        (LAND + " --approve", UPDATE),
        (LAND, UPDATE.replace("topic-7", "other")),
        (LAND, UPDATE.replace("owner/project", "another/project")),
        (LAND, UPDATE.replace("1234abcd..abcde123", "! [rejected]")),
        (LAND, "Draft PR #7 updated (GitHub CI runs on drafts)."),
    ],
)
def test_reading_a_log_or_an_unrelated_push_never_takes_credit(github, command, output):
    assert opened(call(output, 1100, 1110, command=command)) == []


@pytest.mark.parametrize("flag", ["--resume", "--approve", "--no-push", "--discard"])
def test_non_publishing_commands_neither_own_a_branch_nor_extend_the_window(github, flag):
    command = f"{LAND} {flag}"
    assert branches.written_by_command(command, ".") == []
    events = call("", 1000, 1001, command=command)
    events += call(address(7), 1100, 1110, command="gh pr view 7")
    assert opened(events) == []


def test_push_must_be_to_the_pr_head_repository_and_after_creation(github, monkeypatch):
    assert opened(call(UPDATE, 900, 910, command=LAND)) == []
    pulls._known.clear()
    original = github._brief
    monkeypatch.setattr(
        github,
        "_brief",
        lambda *args: {**original(*args), "headRepository": {"nameWithOwner": "fork/p"}},
    )
    assert opened(call(UPDATE, 1100, 1110, command=LAND)) == []


def test_a_new_pr_is_found_even_if_a_test_printed_a_long_listing(github):
    listing = "\n".join(address(number) for number in range(10, 25))
    output = f"{listing}\n== 4/4 push PR for CI\n{address(7)}\nDraft PR opened (GitHub CI started)."
    assert opened(call(output, 1000, 1010, command=LAND)) == [(REPO, 7)]


@pytest.mark.parametrize(
    "output", ['{"number":7}', '{"url":"https://api.github.com/repos/owner/project/pulls/7"}']
)
def test_structured_create_result_without_a_web_link(github, output):
    events = call(output, 1000, 1010, tool="github.create-pull-request")
    events[0]["payload"]["input"] = {"owner": "owner", "repo": "project"}
    assert opened(events) == [(REPO, 7)]
    events[0]["payload"]["name"] = "github.read-pull-request"
    assert opened(events) == []


def test_one_opened_after_the_call_is_somebody_else_s(github):
    assert opened(call(address(7), 900, 910, command="echo a guess at the next number")) == []


def test_a_call_that_failed_after_opening_it_still_opened_it(github):
    assert opened(call(address(7), 1000, 1010, error=True)) == [(REPO, 7)]


def test_one_in_another_repository_counts(github):
    github.opened[("owner/website", 3)] = 1006

    assert opened(call(address(3, "owner/website"), 1000, 1010)) == [("owner/website", 3)]


def test_one_call_may_open_several(github):
    github.opened[(REPO, 8)] = 1008

    assert opened(call(f"{address(7)}\n{address(8)}", 1000, 1010)) == [(REPO, 8), (REPO, 7)]


def test_a_background_run_s_address_is_read_by_a_later_call(github):
    for command, tool in (
        ("gh pr create --fill", "Bash"),
        ("python -u scripts/agent_land.py > land.log", "exec"),
        ('"C:/a b/python.exe" scripts/agent_land.py', "PowerShell"),
        ("bash -lc 'gh pr create --fill'", "RunCommand"),
        ("", "mcp__github__create_pull_request"),
    ):
        started = call("running in the background", 1000, 1001, command=command, tool=tool)
        read = call(address(7), 1030, 1031, command="tail land.log", identity="read")

        assert opened([*started, *read]) == [(REPO, 7)], command


@pytest.mark.parametrize(
    "command", ["cat scripts/agent_land.py", "rg 'gh pr' scripts/agent_land.py", "gh pr list"]
)
def test_reading_about_opening_one_is_not_opening_one(command, github):
    looked = call("def main(): ...", 1000, 1001, command=command)
    read = call(address(7), 1030, 1031, identity="read")

    assert opened([*looked, *read]) == []


def test_a_background_run_s_receipt_is_not_awaited_for_ever(github):
    started = call("running in the background", 1000, 1001, command="gh pr create --fill")
    read = call(address(7), 9000, 9001, command="cat report.txt", identity="read")

    assert opened([*started, *read]) == []


def test_a_later_listing_is_not_a_background_run_s_receipt(github):
    github.opened[(REPO, 8)] = 1006
    started = call("running in the background", 1000, 1001, command="gh pr create --fill")
    listing = call(f"{address(7)}\n{address(8)}", 1030, 1031, identity="read")

    assert opened([*started, *listing]) == []


def test_a_long_listing_is_never_a_receipt(github):
    listing = "\n".join(address(number) for number in range(1, 9))

    assert pulls.mentions(call(listing, 1000, 1010)) == []


def test_calls_copied_from_the_session_it_was_forked_from_do_not_count(github):
    assert opened(call(address(7), 1000, 1010), not_before=1050) == []


# The source opened #7 and pushed to it once; the fork starts at 1050.
SOURCE = [
    *call(address(7), 1000, 1010, identity="open"),
    *call(UPDATE, 1020, 1030, command=LAND, identity="push"),
]
PUSHED_AGAIN = UPDATE.replace("1234abcd..abcde123", "abcde123..99887766")
COMMITTED = "[topic-7 99887766] Fix the rest\n 1 file changed"
QUEUED = "PR #7 joins the merge queue by itself once CI is green."


@pytest.mark.parametrize("runner", RECORDED)
def test_a_fork_that_commits_to_its_sources_pull_request_shows_it(github, runner):
    tool, fields = RECORDED[runner]
    own = call(COMMITTED, 1100, 1110, tool=tool)
    own[0]["payload"]["input"] = json.loads(json.dumps(fields).replace(CREATE, "git commit -m fix"))
    record = branches.PaneBranchRecord(
        "thread", "fork", "", started_at=1050, events=lambda: [*SOURCE, *own]
    )
    assert github_status.statuses([record])["thread"]["number"] == 7


@pytest.mark.parametrize(
    "command,output",
    [
        ("tail land.log", PUSHED_AGAIN),
        ("tail -n 4 land.log", PUSHED_AGAIN.split(".git\r\n")[1]),
        (LAND + " --approve", QUEUED),
        ("gh pr merge 7 --squash", ""),
        (f"gh pr ready {address(7)}", ""),
    ],
)
def test_a_fork_that_pushes_or_merges_its_sources_pull_request_shows_it(github, command, output):
    own = call(output, 1100, 1110, command=command)
    assert opened([*SOURCE, *own], not_before=1050) == [(REPO, 7)]
    # The same call in a session that did not inherit the pull request.
    assert opened(own) == []


def test_a_fork_that_merges_through_a_structured_tool_shows_it(github):
    own = call("{}", 1100, 1110, tool="mcp__github__merge_pull_request")
    own[0]["payload"]["input"] = {"owner": "owner", "repo": "project", "pull_number": 7}
    assert opened([*SOURCE, *own], not_before=1050) == [(REPO, 7)]


@pytest.mark.parametrize(
    "command,output",
    [
        ("gh pr view 7 --json url", address(7)),
        ("tail land.log", UPDATE),  # the push its source already saw
        ("git commit -m other", COMMITTED.replace("topic-7", "another")),
        ("cat history.txt", COMMITTED),
        ("rg joins land.log", QUEUED),
        ("gh pr merge 8", ""),
    ],
)
def test_a_fork_that_only_reads_or_does_something_else_does_not(github, command, output):
    own = call(output, 1100, 1110, command=command)
    assert opened([*SOURCE, *own], not_before=1050) == []


def test_a_fork_that_merges_a_pull_request_its_source_only_read_does_not_own_it(github):
    read = call(address(7), 1020, 1021, command="gh pr view 7")
    own = call("", 1100, 1110, command="gh pr merge 7")
    assert opened([*read, *own], not_before=1050) == []


def test_a_call_without_a_clock_proves_nothing(github):
    assert opened(call(address(7), 0, 1010)) == []


def test_a_cli_that_records_no_calls_is_believed_about_its_own_turn(github):
    assert opened(answer(f"Done: {address(7)}", 1000, 1010)) == [(REPO, 7)]
    assert opened(answer(f"See {address(7)}", 1100, 1110)) == []


def test_prose_proves_nothing_where_the_calls_are_recorded(github):
    events = answer(f"Another agent opened {address(7)}", 1000, 1010, *call("ok", 1001, 1002))

    assert opened(events) == []


@pytest.mark.parametrize(
    "text",
    [
        "https://github.com.evil.example/owner/project/pull/7",
        "https://github.com/owner/project/issues/7",
        "https://github.com/owner/project/pull/new/topic",
        'https://github.com/ow"ner/project/pull/7',
        "https://github.com/owner/project/pull/1234567890",
    ],
)
def test_only_a_pull_request_address_is_read(text, github):
    assert pulls.mentions(call(text, 1000, 1010)) == []


# ------------------------------------------------------------------ asking GitHub


def test_github_is_asked_once_when_a_pull_request_was_opened(github):
    events = call(f"{address(7)} {address(99)}", 1000, 1010)

    assert opened(events) == opened(events) == [(REPO, 7)]
    assert github.lookups == 1


def test_a_pull_request_github_did_not_show_is_asked_for_again_later(github):
    events = call(address(8), 1000, 1010)
    assert opened(events) == []
    github.opened[(REPO, 8)] = 1005
    assert opened(events) == []

    pulls._known[(REPO, 8)] = pulls._Known(read_at=float("-inf"))

    assert opened(events) == [(REPO, 8)]


def test_no_answer_from_github_is_not_kept(github):
    events = call(address(7), 1000, 1010)
    github.down = True
    assert opened(events) == []

    github.down = False

    assert opened(events) == [(REPO, 7)]


def test_a_renamed_repository_s_pull_request_is_listed_once(github, monkeypatch):
    brief = {"url": address(7), "createdAt": "1970-01-01T00:16:45Z"}
    monkeypatch.setattr(
        github_link,
        "graphql",
        lambda *_: {"data": {"r0": {"pullRequest": brief}, "r1": {"pullRequest": brief}}},
    )

    assert opened(call(f"{address(7)} {address(7, 'old/name')}", 1000, 1010)) == [(REPO, 7)]


# ------------------------------------------------------------- the thread's marks


def _thread(events, folder=""):
    return branches.PaneBranchRecord("thread", "thread", folder, events=lambda: events)


def test_a_thread_lists_what_it_opened_without_a_branch_or_a_folder(github):
    shown = github_status.statuses([_thread(call(address(7), 1000, 1010))])["thread"]

    assert (shown["repo"], shown["number"], shown["state"]) == (REPO, 7, "open")
    assert (shown["branch"], shown["title"], shown["url"]) == ("topic-7", "Change 7", address(7))
    assert shown["owned"] and shown["published"] and shown["available"]
    assert shown["others"] == []


def test_a_thread_lists_every_pull_request_it_opened(github):
    github.opened.update({(REPO, 8): 1020, ("owner/website", 7): 1030})
    events = [
        *call(address(7), 1000, 1010, identity="a"),
        *call(address(8), 1015, 1025, identity="b"),
        *call(address(7, "owner/website"), 1027, 1032, identity="c"),
    ]

    shown = github_status.statuses([_thread(events)])["thread"]

    assert [(row["repo"], row["number"]) for row in (shown, *shown["others"])] == [
        ("owner/website", 7),
        (REPO, 8),
        (REPO, 7),
    ]


def test_the_folder_s_branch_gives_way_to_what_the_session_opened(github, monkeypatch, tmp_path):
    stand_in = branches.PaneBranch("main", str(tmp_path), checked_out=True)
    target = github_status.Checkout(REPO, "main", "")
    monkeypatch.setattr(github_status, "ranked_branches", lambda _: [stand_in])
    monkeypatch.setattr(github_status, "checkout", lambda *_: target)
    monkeypatch.setattr(github_status, "_snapshot", lambda *_: github_status._Snapshot())

    quiet = github_status.statuses([_thread([])])["thread"]
    branches._cache.clear()
    shown = github_status.statuses([_thread(call(address(7), 1000, 1010))])["thread"]

    assert (quiet["branch"], quiet["number"]) == ("main", None)
    assert (shown["branch"], shown["number"], shown["others"]) == ("topic-7", 7, [])


def test_one_its_branch_already_leads_to_is_neither_read_nor_listed_twice(github, monkeypatch):
    known = github_status.BranchStatus(
        repo=REPO, branch="topic-7", url=address(7), published=True, state="open", number=7
    )
    monkeypatch.setattr(github_status, "_branch_statuses", lambda *_: [known])

    shown = github_status.statuses([_thread(call(address(7), 1000, 1010))])["thread"]

    assert (shown["number"], shown["others"], github.reads) == (7, [], 0)


def test_two_panes_naming_one_pull_request_share_the_read(github):
    events = call(address(7), 1000, 1010)
    records = [
        branches.PaneBranchRecord(pane, pane, "", events=lambda: events) for pane in ("t1", "t2")
    ]

    panes = github_status.statuses(records)

    assert panes["t1"] == panes["t2"] and panes["t1"]["number"] == 7
    assert github.reads == 1


def test_a_merged_pull_request_is_read_rarely_and_never_looks_stale(github):
    github.state = "MERGED"
    record = _thread(call(address(7), 1000, 1010))
    assert github_status.statuses([record])["thread"]["state"] == "merged"
    slot = github_status._pull_slot(address(7), _fingerprint())
    slot.fetched_at -= github_status._SETTLED_TTL * 2

    shown = github_status.statuses([record])["thread"]

    assert github.reads == 1
    assert shown["fetched_at"] > slot.fetched_at


def test_an_open_pull_request_is_unavailable_while_github_is_down(github):
    record = _thread(call(address(7), 1000, 1010))
    github_status.statuses([record])
    github_status._pull_slot(address(7), _fingerprint()).fetched_at = 0
    github.down = True

    shown = github_status.statuses([record])["thread"]

    assert (shown["number"], shown["available"]) == (7, False)
    assert shown["reason"] == "GitHub could not be reached."


def test_a_pull_request_changed_from_the_app_is_read_again_at_once(github):
    record = _thread(call(address(7), 1000, 1010))
    github_status.statuses([record])
    github.state = "CLOSED"

    cached = github_status.statuses([record])["thread"]
    github_status.changed_here("Owner/Project", 7, "topic-7")
    shown = github_status.statuses([record])["thread"]

    assert (cached["state"], shown["state"], github.reads) == ("open", "closed", 2)


def test_a_board_showing_a_changed_pull_request_reads_on_its_next_request(github):
    record = _thread(call(address(7), 1000, 1010))
    key = "thread:changed-here"
    try:
        github_status.board(key, [record], wait=5)
        github.state = "CLOSED"
        github_status.changed_here(REPO, 8)
        unrelated = github_status.board(key, [record], wait=5)
        github_status.changed_here(REPO, 7)
        shown = github_status.board(key, [record], wait=5)
    finally:
        github_status._boards.pop(key, None)

    assert unrelated["panes"]["thread"]["state"] == "open"
    assert shown["panes"]["thread"]["state"] == "closed"


def test_nothing_is_asked_without_a_github_connection(github, monkeypatch):
    monkeypatch.setattr(github_link, "credential", lambda: None)

    assert github_status.statuses([_thread(call(address(7), 1000, 1010))]) == {"thread": None}
    assert github.lookups == 0


def _fingerprint():
    return github_status.hashlib.sha256(b"token").hexdigest()


def test_background_opening_in_transcript_verifies_receipt_in_thread_record(github, monkeypatch):
    """An opening command recorded in the CLI transcript pairs with its receipt in own events."""
    transcript_events = call(
        "running in background", 1000, 1005, command="python scripts/agent_land.py", identity="t1"
    )
    own_events = call(
        f"done\n{address(7)}\n", 1040, 1050, command="python scripts/agent_land.py", identity="o1"
    )
    monkeypatch.setattr(branches.agent_transcript, "can_read", lambda agent: agent == "antigravity")
    monkeypatch.setattr(branches.agent_transcript, "stamp", lambda *a, **kw: (100, 1))
    monkeypatch.setattr(
        branches.agent_transcript, "read_events", lambda *a, **kw: transcript_events
    )
    monkeypatch.setattr(branches.claude_subagents, "stamp", lambda *a, **kw: None)
    monkeypatch.setattr(branches.claude_subagents, "read_files", lambda *a, **kw: [])

    record = branches.PaneBranchRecord(
        "thread",
        "h1",
        "",
        agent="antigravity",
        session_id="conv-1",
        events=lambda: own_events,
    )
    shown = github_status.statuses([record])["thread"]
    assert shown is not None and shown["number"] == 7


def test_persisted_verified_pull_requests_survive_restart_and_missing_local_evidence(github):
    """A verified PR remains accessible after caches clear and local evidence disappears."""
    github.state = "MERGED"
    saved: list[dict] = []
    initial = branches.PaneBranchRecord(
        "thread",
        "h-persist",
        "",
        events=lambda: call(address(7), 1000, 1010),
        saved_prs=lambda: list(saved),
        on_prs=lambda items: saved.clear() or saved.extend(items),
    )
    first = github_status.statuses([initial])["thread"]
    assert first is not None and first["number"] == 7 and first["state"] == "merged"
    assert [row["number"] for row in saved] == [7]

    # Simulate process restart + missing local events/transcript + GitHub temporarily offline.
    pulls._known.clear()
    branches._cache.clear()
    github_status._pull_slot.cache_clear()
    github.down = True

    after_restart = branches.PaneBranchRecord(
        "thread",
        "h-persist",
        "",
        events=lambda: [],
        saved_prs=lambda: list(saved),
        on_prs=lambda items: saved.clear() or saved.extend(items),
    )
    restored = github_status.statuses([after_restart])["thread"]
    assert restored is not None
    assert restored["number"] == 7
    assert restored["state"] == "merged"
    assert restored["url"] == address(7)
