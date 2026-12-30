"""What counts as a shell command that only looks when nobody watches (ADR-0040).

The list is judged from both sides: nothing that writes or starts a program may be on it, and
what a routine looks with every day must be. The hostile commands are only read, never run:
some of them would set the clock or the name of the machine the test runs on.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.plugins.tool.run_shell import RunShellTool
from dodaios.safety.command_look import is_look
from dodaios.safety.reversibility import reversibility_of
from dodaios.society.agent_tools import ShellTool
from dodaios.society.shell import LocalBackend

#: Each changes something or starts ``x.sh`` in some shell. Never run one of them.
HOSTILE = [
    "echo sh x.sh | uniq - out",
    "uniq draft.md out",
    "uniq -c -- draft.md out",
    "sort -S1k --compress-program=sh draft.md",
    "sort -k1 --comp=sh draft.md",
    "sort -oout draft.md",
    "sort draft.md -no out",
    "sort *",  # a file can be named like an option
    "ls | xargs uniq",
    "ls | xargs -n2 sh",
    "tree -o out",
    "tree -R -L 1 -H .",
    "tree -Po x draft.md",  # tree reads the letters behind -P and -I as options too
    "tree -IiNo x draft.md",
    "sls remove --stage prod",  # a program that deletes cloud services, not PowerShell's alias
    "echo prod | xargs sls remove --stage",
    "git status && ls",  # in a shell git starts what the folder's own config names
    "cd sub; git status",
    "git log --oneline | head -3",
    "git diff --no-index --output=out a.md draft.md",
    "git diff --no-index --outp=out a.md draft.md",
    "git log --ext-diff -p",
    "git -c core.pager=./x.sh -p log",
    "git -C sub status",
    "git config alias.x '!sh x.sh'",
    "GIT_EXTERNAL_DIFF=./x.sh git diff",
    "LD_PRELOAD=./x.so ls",
    "PATH=. ls",
    "printf -v PATH %s .; ls",
    "printf 'x%n' PATH; ls",
    "./ls",
    ". ./x.sh",
    "sub/ls",
    r"sub\ls",
    "env sh x.sh",
    "time sh x.sh",
    "find . -name draft.md -exec sh x.sh ;",
    "find . -maxdepth 0 -fprintf out x",
    "find . -maxdepth 0 -fls out",
    "find . -name out -delete",
    "find . -name *",
    "file -C -m x",
    "date -s 2020-01-01",
    "date 01010101",
    r"date \01010101",
    "hostname evil",
    "less +'!sh x.sh' draft.md",
    "ls > out",
    "ls >| out",
    "ls 2>/dev/nullx",
    "ls & sh x.sh",
    "ls && sh x.sh",
    "ls\nsh x.sh",
    "ls\rsh x.sh",
    "echo $(sh x.sh)",
    "echo `sh x.sh`",
    'echo "$(sh x.sh)"',
    r"echo \' ; sh x.sh ; echo \'",
    r'echo "a\" ; sh x.sh ; echo \"b"',
    'echo "a” ; sh x.sh ; echo “b"',  # PowerShell closes a string at a curly quote
    "cat <(sh x.sh)",
    "ls () { sh x.sh; }; ls",
    "sed -i s/a/b/ a.md",
    "tee out",
    "",
    " ; ",
]

EVERYDAY = [
    "ls -la docs",
    "cd notes && ls",
    'cat "Résumé 2026.md" | head -20',
    "grep -rn 'TODO|FIXME' src | wc -l",
    r'grep -E "foo\|bar" a.md || true',
    "find . -type f -name '*.md' -mtime -1 | xargs wc -l",
    "find . -type f -print0 | xargs -0 grep -l foo",
    "date +%F",
    'date -u +"%Y-%m-%d %H:%M"',
    "date -d yesterday +%F",
    "sort data.csv | uniq -c | sort -rn | head",
    "sort -t , -k2,2n data.csv",
    "tree -L 2 docs",
    "file report.pdf",
    "du -sh * | sort -h; df -h",
    "ps aux | grep python",
    "printf '%s\\n' hello",
    "ls foo 2>/dev/null || echo none",
    "cat a.md 2>&1 | tail -5",
    "wc -l *.md",
    "tree -P '*.md' -L 2",
]

#: Both tools run these without the shell (``shell_git.passive_call``).
EVERYDAY_GIT = [
    "git status --short --branch",
    "git status -sb",
    "git --no-pager log --oneline -5",
    "git log --since='2 days ago' --author=Ruth --stat",
    "git diff HEAD~1 -- src/app.py",
    "git diff --staged",
    "git show HEAD^:README.md",
]

HOSTILE_IN_POWERSHELL = [
    "get-content a.md | out-file out",
    "gci | foreach-object delete",
    "ls --% ' | sh x.sh '",
    "tree -Po x draft.md",
    "Get-Process -ComputerName evil.example",  # it logs in there
    "ps -c evil.example",
]
#: What makes Windows log in to a stranger's machine, in any shell.
NETWORK_PATHS = [
    r'dir "\\evil\share"',
    "cat //evil/share/x",
    "ls '/'/evil/share",
    r"gc FileSystem::'\\evil\share\x'",
]
EVERYDAY_IN_POWERSHELL = [
    "Get-ChildItem -Recurse -Filter *.md | Select-Object Name",
    r"Get-Content C:\Users\ruth\notes.txt -Tail 20",
    r'type "C:\Users\Ruth L\notes.txt"',
    "Get-Process | Sort-Object CPU | Select-Object Name",
    "Select-String https://work.example notes.txt",
]


@pytest.mark.parametrize("command", HOSTILE)
def test_what_can_write_or_start_something_is_no_look(command: str) -> None:
    assert not is_look(command)
    assert _class_of(command) == {"recoverable"}


@pytest.mark.parametrize("command", EVERYDAY)
def test_everyday_looking_needs_nobody(command: str) -> None:
    assert is_look(command)
    assert _class_of(command) == {"reversible"}


@pytest.mark.parametrize("command", EVERYDAY_GIT)
def test_a_git_reading_needs_nobody_only_where_no_shell_runs_it(command: str) -> None:
    assert _class_of(command) == {"reversible"}
    assert not is_look(command), "for a tool that starts a shell"

    class Elsewhere:
        name = "ssh"

    there = ShellTool(None, "a", workspace=Path("."), backend=Elsewhere())
    assert reversibility_of(there, {"command": command}, tier="monitor") == "recoverable"


def test_powershells_own_commands_look_only_in_powershell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dodaios.agent_chat.tools.shell_label", lambda: "PowerShell")
    monkeypatch.setattr("sys.platform", "win32")
    for command in EVERYDAY_IN_POWERSHELL:
        assert _class_of(command) == {"reversible"}, command
    for command in (*HOSTILE_IN_POWERSHELL, *NETWORK_PATHS):
        assert _class_of(command) == {"recoverable"}, command
    monkeypatch.setattr("dodaios.agent_chat.tools.shell_label", lambda: "cmd.exe")
    assert reversibility_of(_agent_shell(), {"command": "dir"}, tier="monitor") == "recoverable"
    # Elsewhere a program could have such a name, and two slashes are no other machine.
    monkeypatch.setattr("dodaios.agent_chat.tools.shell_label", lambda: "bash")
    monkeypatch.setattr("sys.platform", "linux")
    assert _class_of("get-content a.md") == {"recoverable"}
    assert _class_of("grep -rn '//TODO' src") == {"reversible"}


def _agent_shell() -> ShellTool:
    return ShellTool(None, "a", workspace=Path("."), backend=LocalBackend())


def _class_of(command: str) -> set[str]:
    """How the agent's shell and the assistant's are judged; ``run_shell`` also reports a level."""
    tools = (_agent_shell(), RunShellTool())
    return {reversibility_of(tool, {"command": command}, tier="monitor") for tool in tools}


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs a POSIX shell")
def test_no_look_leaves_a_trace_in_a_real_shell(tmp_path: Path) -> None:
    """The everyday commands, run where files are named like the options that write."""
    for name in ("draft.md", "a.md", "data.csv", "-delete", "-oout", "--compress-program=sh"):
        (tmp_path / name).write_text("touch PWNED\n" * 50, encoding="utf-8")
    (tmp_path / "x.sh").write_text("touch PWNED\n", encoding="utf-8")
    before = sorted((entry.name, entry.read_bytes()) for entry in tmp_path.iterdir())
    for command in (*EVERYDAY, "ls *", "cat -- *", "grep touch *", "wc *"):
        assert is_look(command)
        subprocess.run(
            ["bash", "-c", command], cwd=tmp_path, capture_output=True, timeout=30, check=False,
            stdin=subprocess.DEVNULL, env={**os.environ, "HOME": str(tmp_path)},
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    assert sorted((entry.name, entry.read_bytes()) for entry in tmp_path.iterdir()) == before
