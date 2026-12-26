"""Every coding CLI's way of recording a shell command is read, and none is trusted too far."""

import json
import subprocess
import time
from pathlib import Path

import pytest

from dodaios.agentic_ide import agent_transcript, session_calls
from dodaios.agentic_ide import session_branches as branches

CREATE = "git worktree add -b agent/topic ../wt origin/main"

#: Code mode as it really records a task: commands in a list, the folder in a variable.
CODE_MODE = (
    'store("w","C:/work/wt"); await Promise.allSettled([' + json.dumps(CREATE) + ',"git status"]'
    ".map(cmd=>tools.exec_command({cmd,max_output_tokens:3800})))"
    ".then(r=>r.forEach(x=>text(x.value??x.reason)))\n"
)
POWERSHELL = '"C:\\\\windows\\\\System32\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe" -Command '

#: How each CLI the app offers records one shell command: its tool and its input.
RECORDED = {
    "claude": ("Bash", {"command": CREATE, "description": "Create a worktree"}),
    "claude-powershell": ("PowerShell", {"command": CREATE}),
    "codex-code-mode": ("exec", {"input": CODE_MODE}),
    "codex-exec-command": ("exec_command", {"cmd": CREATE, "workdir": "."}),
    "codex-argv": ("shell", {"command": ["bash", "-lc", CREATE]}),
    "codex-stream-windows": ("RunCommand", {"command": f"{POWERSHELL}'{CREATE}'"}),
    "codex-stream-macos": ("RunCommand", {"command": f"/bin/zsh -lc '{CREATE}'"}),
    "codex-stream-linux": ("RunCommand", {"command": f'bash -lc "{CREATE}"'}),
    "cursor": ("shell", {"command": CREATE, "workingDirectory": "."}),
    "opencode": ("bash", {"command": CREATE, "workdir": "."}),
    "kimi": ("Shell", {"command": CREATE}),
    "grok-build": ("run_terminal_command", {"command": CREATE, "description": "Branch"}),
    "antigravity": ("run_command", {"CommandLine": CREATE, "Cwd": "."}),
    "gemini": ("run_shell_command", {"command": CREATE, "dir_path": "."}),
    "api": ("RunCommand", {"command": CREATE}),
    "mcp-shell": ("mcp__dodaios__run_shell", {"command": CREATE}),
    "unheard-of": ("some_future_terminal", {"command": CREATE}),
}


def run(tool, arguments, output="", *, error=False, started=1000.0, ended=1010.0, **result):
    return [
        {
            "kind": "tool_call",
            "ts_ms": started * 1000,
            "payload": {"call_id": "call", "name": tool, "input": arguments},
        },
        {
            "kind": "tool_result",
            "ts_ms": ended * 1000,
            "payload": {"call_id": "call", "output": output, "is_error": error, **result},
        },
    ]


@pytest.fixture
def repository(tmp_path, monkeypatch):
    branches._cache.clear()
    branches._creations.clear()
    branches._absent.clear()
    branches._commons.clear()
    monkeypatch.setattr(agent_transcript, "can_read", lambda _: True)
    for args in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "seed")):
        _git(tmp_path, *args)
    return tmp_path


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@example.invalid", "-c", "user.name=T"]
        + ["-c", "core.hooksPath=/dev/null", *args],
        check=True,
        capture_output=True,
    )


def _thread(repo, events):
    return branches.PaneBranchRecord("thread", "thread", str(repo), events=lambda: events)


@pytest.mark.parametrize("cli", RECORDED)
def test_every_cli_s_branch_is_found(cli, repository):
    tool, arguments = RECORDED[cli]
    started = time.time() - 1
    _git(repository, "branch", "agent/topic")
    events = run(tool, arguments, started=started, ended=time.time() + 1)

    owned = branches.owned_branch(_thread(repository, events))

    assert owned is not None and owned.branch == "agent/topic"


@pytest.mark.parametrize("cli", RECORDED)
def test_every_cli_s_deleted_branch_is_passed_on_for_github_to_prove(cli, repository):
    tool, arguments = RECORDED[cli]
    events = run(tool, arguments, "done")

    listed = branches.ranked_branches(_thread(repository, events))

    assert [(branch.branch, branch.unproven) for branch in listed] == [("agent/topic", True)]


def test_only_a_script_tool_s_input_is_read_as_a_script(tmp_path):
    events = run("read_file", {"input": CODE_MODE})

    assert branches.created_branches(events, str(tmp_path), unconfirmed=True) == []


def test_a_branch_git_reports_counts_when_the_call_mentions_it(repository):
    reported = "Switched to a new branch 'agent/topic'"
    put_together = {"command": "B=agent/topic; git switch -c $B"}
    elsewhere = {"command": "cat other-session.log"}

    def found(arguments):
        events = run("Bash", arguments, reported)
        return branches.created_branches(events, str(repository), unconfirmed=True)

    assert [(made.branch, made.confirmed) for made in found(put_together)] == [
        ("agent/topic", False)
    ]
    assert found(elsewhere) == []


def test_a_failed_call_needs_the_repository_to_show_its_branch(repository):
    arguments = {"command": "git switch -c agent/topic && npm test"}
    started = time.time() - 1
    events = run("Bash", arguments, "1 failed", error=True, started=started, ended=time.time() + 1)
    record = _thread(repository, events)
    # Nothing says the branch was ever created: it is not even offered to GitHub.
    assert list(branches._creations_of(record)) == []

    _git(repository, "branch", "agent/topic")
    branches._creations.clear()

    (created,) = branches._creations_of(record)
    assert created.branch == "agent/topic" and created.confirmed


def test_a_command_without_a_known_folder_places_nobody(tmp_path):
    folder = str(tmp_path)
    elsewhere = tmp_path / "elsewhere"

    def worked(command):
        wrapped = {"command": f'bash -lc "{command}"'}
        return [at for at, _ in branches.worked_folders(run("RunCommand", wrapped), folder)]

    assert worked("git push") == []
    assert worked(f"git -C {elsewhere.as_posix()} push") == [str(elsewhere)]
    assert worked(f"cd {elsewhere.as_posix()} && git push") == [str(elsewhere)]


@pytest.mark.parametrize(
    "command",
    ["git push origin x", "cd a && bash -c 'git push'", "./push.sh -c x", "bash run.sh now"],
)
def test_only_a_line_that_is_one_shell_call_is_unwrapped(command):
    assert session_calls._unwrapped(command) is None


def test_code_mode_with_a_variable_folder_places_nobody(tmp_path):
    source = 'tools.exec_command({cmd:"git push",workdir:load("w")})'
    shorthand = 'const workdir="x"; tools.exec_command({cmd:"git push",workdir})'
    plain = 'tools.exec_command({cmd:"git push"})'

    def worked(script):
        events = run("exec", {"input": script})
        return [at for at, _ in branches.worked_folders(events, str(tmp_path))]

    assert worked(source) == worked(shorthand) == []
    assert worked(plain) == [str(tmp_path)]


def test_a_template_literal_is_read_across_lines(tmp_path):
    script = "tools.exec_command({cmd:`git fetch\ngit switch -c agent/topic`,workdir:load('w')})"

    events = run("exec", {"input": script})

    found = branches.created_branches(events, str(tmp_path), unconfirmed=True)

    assert [made.branch for made in found] == ["agent/topic"]


@pytest.mark.parametrize("name", ["$B", "claude/$topic", "$(date)", "a*", "-f", "x..{y}"])
def test_a_variable_is_not_a_branch(name, tmp_path):
    assert branches.created_by_command(f"git switch -c {name}", str(tmp_path)) == []


def test_a_call_reported_only_when_it_ended_still_says_when_it_began():
    events = run("bash", {"command": "x"}, started=1010.0, ended=1010.0, duration_ms=9000)

    (call,) = session_calls.tool_runs(events)

    assert (call.called_at, call.ended_at) == (1001.0, 1010.0)


def test_a_result_without_its_call_is_ignored():
    _, result = run("bash", {"command": "x"})

    assert list(session_calls.tool_runs([result])) == []


def test_landing_with_interpreter_options_counts_as_a_push(tmp_path):
    command = "python -u scripts/agent_land.py --skip-tests"

    assert branches.written_by_command(command, str(tmp_path)) == [str(tmp_path)]
    assert branches.written_by_command("python other.py agent_land.py", str(tmp_path)) == []


def test_the_thread_s_own_record_is_read_beside_the_transcript(repository, monkeypatch):
    """A thread that changed its CLI keeps the branches of the CLI before it."""
    started = time.time() - 1
    _git(repository, "branch", "before")
    _git(repository, "branch", "after")
    window = {"started": started, "ended": time.time() + 1}
    now = run("Bash", {"command": "git switch -c after"}, **window)
    earlier = run("RunCommand", {"command": "bash -lc 'git switch -c before'"}, **window)
    monkeypatch.setattr(agent_transcript, "read_events", lambda *_, **__: now)
    record = branches.PaneBranchRecord(
        "thread", "thread", str(repository), "claude", "session", events=lambda: [*earlier, *now]
    )

    assert {branch.branch for branch in branches.ranked_branches(record)} == {"before", "after"}


def test_the_thread_s_own_record_stands_in_for_a_missing_transcript(repository, monkeypatch):
    """A session that ran on another computer has no transcript on this one."""
    events = run("Bash", {"command": f"cd {repository.as_posix()} && git commit -m x"})
    monkeypatch.setattr(agent_transcript, "read_events", lambda *_, **__: None)
    record = branches.PaneBranchRecord(
        "thread", "thread", str(repository), "cursor", "session", events=lambda: events
    )

    assert [Path(folder) for folder, _ in branches._evidence(record).worked] == [repository]


def test_a_thread_s_own_record_is_not_read_again_until_it_says_so(repository):
    reads: list[int] = []
    newest = 1

    def events():
        reads.append(newest)
        return run("Bash", {"command": f"git switch -c agent/{newest}"}, "x")

    record = branches.PaneBranchRecord(
        "thread", "stamped", str(repository), events=events, events_stamp=lambda: newest
    )

    def found():
        for entry in branches._cache.values():
            entry.read_at -= 60
        return [made.branch for made in branches._evidence(record).candidates]

    assert found() == found() == ["agent/1"]
    newest = 2
    assert found() == ["agent/2"]
    assert reads == [1, 2]


def test_a_grown_record_takes_apart_only_its_new_command_lines(repository, monkeypatch):
    """A busy session's record is read again as it grows; its old lines are not split again."""
    split: list[str] = []
    for name in ("_unwrap", "_split_chain"):
        original = getattr(session_calls, name)

        def track(command, original=original):
            split.append(command)
            return original(command)

        monkeypatch.setattr(session_calls, name, track)
    parts = [run("RunCommand", {"command": "bash -lc 'git switch -c agent/one'"}, "x")]
    record = branches.PaneBranchRecord(
        "thread",
        "growing",
        str(repository),
        events=lambda: [event for part in parts for event in part],
        events_stamp=lambda: len(parts),
    )

    def found():
        for entry in branches._cache.values():
            entry.read_at -= 60
        return {made.branch for made in branches._evidence(record).candidates}

    assert found() == {"agent/one"}
    assert any("agent/one" in command for command in split)
    before = len(split)
    parts.append(
        run(
            "RunCommand",
            {"command": "bash -lc 'git switch -c agent/two'"},
            "x",
            started=2000.0,
            ended=2010.0,
        )
    )

    assert found() == {"agent/one", "agent/two"}
    assert any("agent/two" in command for command in split[before:])
    assert not any("agent/one" in command for command in split[before:])


def test_a_record_read_asks_the_file_system_once_per_folder(repository, monkeypatch):
    entered: list[str] = []
    original = session_calls.enter

    def track(cwd, target):
        entered.append(target)
        return original(cwd, target)

    monkeypatch.setattr(session_calls, "enter", track)
    folder = repository.as_posix()
    events = [
        event
        for number in range(3)
        for event in run("Bash", {"command": f"cd {folder} && git commit -m {number}"})
    ]
    with session_calls.remembering():
        worked = branches.worked_folders(events, str(repository))

    assert [Path(found) for found, _ in worked] == [repository] * 3
    assert entered == [folder]


def test_outside_a_record_read_nothing_is_remembered(monkeypatch):
    split: list[str] = []
    original = session_calls._split_chain

    def track(command):
        split.append(command)
        return original(command)

    monkeypatch.setattr(session_calls, "_split_chain", track)
    chain = session_calls._simple_commands("git status && git push")
    chain[0].append("changed by a caller")
    assert session_calls._simple_commands("git status && git push") == [
        ["git", "status"],
        ["git", "push"],
    ]
    with session_calls.remembering() as answers:
        session_calls._simple_commands("git status")
        session_calls._simple_commands("git status")
    assert split.count("git status") == 1
    assert list(answers) == [("chain", "git status")]
    session_calls._simple_commands("git status")
    assert split.count("git status") == 2


def test_a_thread_without_a_folder_never_reads_this_process_s_own(repository, monkeypatch):
    monkeypatch.chdir(repository)
    record = branches.PaneBranchRecord(
        "thread", "elsewhere", "", events=lambda: run("Bash", {"command": CREATE})
    )

    assert branches.ranked_branches(record) == []


def test_history_prefilter_skips_unrelated_shell_parsing(monkeypatch):
    parsed = []
    original = session_calls._unwrapped

    def track(command):
        parsed.append(command)
        return original(command)

    monkeypatch.setattr(session_calls, "_unwrapped", track)
    ignored = run("shell", {"command": "bash -lc 'cat README.md'"})
    branch = run("shell", {"command": "bash -lc 'git branch topic'"}, "Process exited with code 0")
    landing = run("shell", {"command": "python scripts/agent_land.py"})
    record = branches.PaneBranchRecord("pane", "thread", ".")
    result = branches._read_from(ignored + branch + landing, record)
    assert [c.branch for c in result.candidates] == ["topic"]
    assert result.opening_times == (1000.0,)
    assert result.worked == [(".", 1010.0)]
    assert not any("README" in item for item in parsed)
