"""A value substituted into a shell_cmd step stays one argument."""

from __future__ import annotations

import asyncio
import json
import shlex
import sys
from pathlib import Path
from typing import Any

import pytest

from dodaios.core.bus import EventBus
from dodaios.workflows.runner import WorkflowRunner, _shell_argv
from dodaios.workflows.schema import ShellCmdStep
from tests.fakes.canary_repository import (  # noqa: F401 - fixtures
    CanaryRepository,
    canary_repository,
    git,
    person_home,
)

_VALUES = ("a.txt -exec touch marker ;", 'a.txt" -exec touch marker ; -name "a.txt', "it's")


@pytest.mark.parametrize("placeholder", ["{{input.x}}", '"{{input.x}}"'])
@pytest.mark.parametrize("value", _VALUES)
async def test_a_value_never_becomes_more_than_one_argument(
    tmp_path: Path, placeholder: str, value: str
) -> None:
    script = tmp_path / "argv.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    step = ShellCmdStep(command=f'"{sys.executable}" "{script}" --name {placeholder}')
    store: Any = None  # the step runs on its own; nothing is recorded
    output = await WorkflowRunner(store, EventBus())._run_shell_cmd(step, {}, {"x": value})
    assert json.loads(output) == ["--name", value]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX find")
async def test_a_value_cannot_start_a_second_program(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    step = ShellCmdStep(command="find . -maxdepth 1 -name {{prev.output}}", cwd=str(tmp_path))
    store: Any = None
    outputs = {"prev": f"a.txt -exec touch {tmp_path / 'marker'} ;"}
    await WorkflowRunner(store, EventBus())._run_shell_cmd(step, outputs, {})
    assert not (tmp_path / "marker").exists()


@pytest.mark.parametrize(
    "command",
    [
        "{{input.x}} --version",
        'sh -c "echo {{ input.x }}"',
        "bash -lc {{input.x}}",
        'powershell -c "echo {{input.x}}"',
        "cmd /c echo {{input.x}}",
        "python3.12 -c{{input.x}}",
        "node --eval={{input.x}}",
        # An option in front that takes a value of its own, or stands behind -c.
        'bash -euo pipefail -c "echo {{input.x}} | cat"',
        'bash --rcfile ./x.sh -c "echo {{input.x}}"',
        'bash -c -x "echo {{input.x}}"',
        "bash -cx {{input.x}}",
        "python3 -W ignore -c \"print('{{input.x}}')\"",
        'python -X dev -c "print({{input.x}})"',
        'node --require ./a.js -e "f({{input.x}})"',
        'perl -I ./lib -ne "print {{input.x}}" f.txt',
        'php -d a=b -r "echo {{input.x}};"',
        # Another program starts the shell or the interpreter.
        'env LC_ALL=C bash -c "echo {{input.x}}"',
        'timeout 60 bash -c "echo {{input.x}}"',
        'sudo -u bob sh -c "echo {{input.x}}"',
        'docker exec -i box sh -c "echo {{input.x}}"',
        'docker run --rm --entrypoint sh img -c "echo {{input.x}}"',
        'find . -exec sh -c "echo {{input.x}}" ;',
        'uv run python -c "print({{input.x}})"',
        "timeout 60 {{input.x}}",
        "env A=1 {{input.x}}",
        # Other names for the same thing.
        'mksh -c "echo {{input.x}}"',
        'ssh host "echo {{input.x}}"',
        "nice -n 5 ssh -p 22 host uptime {{input.x}}",
        "wsl echo {{input.x}}",
        'su - bob -c "echo {{input.x}}"',
        'flock /tmp/lock -c "echo {{input.x}}"',
        'osascript -l JavaScript -e "f({{input.x}})"',
        'Rscript --vanilla -e "print({{input.x}})"',
        'deno eval "f({{input.x}})"',
        'pwsh -NoProfile -Command "echo {{input.x}}"',
        'sg root -c "echo {{input.x}}"',
        'sshpass -p pw ssh -p 22 host "echo {{input.x}}"',
        'autossh -M 0 host "echo {{input.x}}"',
        'elixir --eval "IO.puts({{input.x}})"',
        'erl -eval "io:format({{input.x}})"',
        'docker run --entrypoint=sh img -c "echo {{input.x}}"',
        'gcloud compute ssh vm --command "echo {{input.x}}"',
        'git submodule foreach "echo {{input.x}}"',
        'git rebase -x "make {{input.x}}" main',
        'ssh -o "ProxyCommand=nc {{input.x}} 22" host',
        # The value stands where a starter expects its program, behind options too.
        "sudo -u bob {{input.x}}",
        "timeout -s KILL 10 {{input.x}}",
        "env -S{{input.x}}",
        "conda run -n base {{input.x}}",
        "flock -n /tmp/lock {{input.x}}",
        "find a.txt -exec {{input.x}} {} ;",
        "uv run {{input.x}}",
        "npx -y {{input.x}}",
        "uv run -- {{input.x}}",
        "uv run --with rich {{input.x}}",
        "uv tool run {{input.x}}",
        "mamba run --name base {{input.x}}",
        "runuser -u bob -- {{input.x}}",
        "flock --timeout 10 /tmp/lock {{input.x}}",
        # The option that names a file counts only as an option of the program itself.
        "powershell -NoProfile -Command Get-ChildItem -File {{input.x}}",
        "powershell -NoProfile Get-ChildItem -File {{input.x}}",
        "pwsh -c Get-ChildItem -Recurse -File {{input.x}}",
        "wsl grep -e {{input.x}} a.txt",
        "wsl -d Ubuntu sed -e {{input.x}} a.txt",
    ],
)
async def test_a_value_is_never_the_program_or_a_part_of_a_script(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def started(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the command was started")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", started)
    store: Any = None
    step = ShellCmdStep(command=command)
    with pytest.raises(RuntimeError, match="cannot name the program"):
        await WorkflowRunner(store, EventBus())._run_shell_cmd(step, {}, {"x": "hi"})


@pytest.mark.parametrize(
    ("command", "value"),
    [
        ("python {{input.x}}", "-cprint(1)"),
        ("node {{input.x}}", "--eval=1"),
        ('perl -ne "print" {{input.x}}', "-esystem(1)"),
        ("ssh {{input.x}} uptime", "-oProxyCommand=touch marker"),
        ("ssh -p 22 {{input.x}} uptime", "-oProxyCommand=touch marker"),
    ],
)
def test_a_value_cannot_be_the_option_that_brings_a_script(command: str, value: str) -> None:
    with pytest.raises(RuntimeError, match="cannot name the program"):
        _shell_argv(command, {}, {"x": value})


@pytest.mark.parametrize(
    "command",
    [
        'runner new-session -d "echo {{input.x}}"',
        'runner "LC_ALL=C cd /srv && deploy {{input.x}}"',
        'runner "/srv/deploy {{input.x}}"',
        'runner "restart --now {{input.x}}"',
        'runner --exec "restart {{input.x}}"',
        "runner '--command=restart {{input.x}}'",
        'runner "python job.py {{input.x}}"',
        # Programs known to hand a line to a shell, here or on another machine.
        'tmux new-session -d "make {{input.x}}"',
        'hyperfine "make {{input.x}}"',
        "adb -s phone shell input text {{input.x}}",
        "plink -P 22 host uptime {{input.x}}",
        "gcloud compute ssh vm -- uptime {{input.x}}",
    ],
)
def test_a_line_for_an_unknown_program_takes_no_shell_syntax(command: str) -> None:
    for value in ("a; touch marker", "a | sh", "$(touch marker)", "a\ntouch marker"):
        with pytest.raises(RuntimeError, match="cannot name the program"):
            _shell_argv(command, {}, {"x": value})
    assert _shell_argv(command, {}, {"x": "it's (new)"})


@pytest.mark.parametrize(
    ("command", "value"),
    [
        ("python app.py -c {{input.x}}", "app.toml"),
        ("python -u app.py -c {{input.x}}", "app.toml"),
        ("python -m pytest -c {{input.x}} tests", "pytest.ini"),
        ("python calc.py {{input.x}}", "-5"),
        ('python -c "import sys; print(sys.argv)" {{input.x}}', "-5"),
        ("bash -eu deploy.sh -e {{input.x}}", "prod"),
        ("node --enable-source-maps dist/index.js -p {{input.x}}", "3000"),
        ("node -r ./setup.js index.js -p {{input.x}}", "3000"),
        ('perl -i -pe "s/a/b/" {{input.x}}', "a.txt"),
        ("bun run dev -p {{input.x}}", "3000"),
        ("env MODE={{input.x}} python job.py", "fast"),
        ("timeout {{input.x}} python job.py", "90s"),
        ("timeout 60 python job.py {{input.x}}", "a"),
        ("flock /tmp/lock python job.py {{input.x}}", "a"),
        ("ssh {{input.x}} uptime", "bob@host"),
        ("powershell -NoProfile -File job.ps1 {{input.x}}", "a"),
        ("wsl -e python3 job.py {{input.x}}", "a"),
        ('docker run -e "MSG=Hello {{input.x}}" img', "Bob"),
        ("docker run --name node -p {{input.x}}:80 img", "8080"),
        ("grep -rn python -e {{input.x}} .", "import"),
        ("cp -r {{input.x}} /backup", "data"),
        ("npm run start -- -p {{input.x}}", "3000"),
        ('git commit -m "Update {{input.x}}"', "docs; tests & more"),
        ('git commit -am "test {{input.x}}"', "a; b"),
        ('notify-send "Backup {{input.x}}"', "done; 3 files"),
        ('cp "/srv/My Files/{{input.x}}" /backup', "a & b.txt"),
        ('python job.py --command "echo {{input.x}}"', "a; b"),
        ("ssh -p 2222 {{input.x}} uptime", "bob"),
        ("ssh -i key -o BatchMode=yes {{input.x}} uptime", "bob"),
        ("ssh -p {{input.x}} host uptime", "22"),
        ("ssh -o ConnectTimeout={{input.x}} host uptime", "5"),
        ("flock {{input.x}} python job.py", "lock"),
        ("sudo -u {{input.x}} id", "bob"),
        ("watch -n {{input.x}} date", "5"),
        ("timeout -s {{input.x}} 10 python a.py", "KILL"),
        ("expect -f job.exp {{input.x}}", "-5"),
        ("node --max-old-space-size={{input.x}} app.js", "4096"),
        ("uv run --python {{input.x}} job.py", "3.12"),
        ("npx prettier {{input.x}}", "a.ts"),
        ("poetry run dvc run {{input.x}}", "a"),
        ("git cherry-pick -x {{input.x}}", "abc"),
        ("tmux new-session -s {{input.x}}", "work"),
    ],
)
def test_ordinary_commands_take_a_value(command: str, value: str) -> None:
    filled = [word.replace("{{input.x}}", value) for word in shlex.split(command)]
    assert _shell_argv(command, {}, {"x": value}) == filled


@pytest.mark.parametrize(
    "command",
    [
        'claude -p "find the main points in: {{input.x}}"',
        'codex exec "run pytest -x and fix: {{input.x}}"',
        'claude "/review {{input.x}}"',
        'gh issue create -t "Nightly" -b "test results: {{input.x}}"',
        'terminal-notifier -title Dodaios -message "test results: {{input.x}}"',
        'task add "test {{input.x}}"',
        'tmux display-message "make finished: {{input.x}}"',
        "pwsh job.ps1 {{input.x}}",
        "powershell -ExecutionPolicy Bypass -File job.ps1 {{input.x}}",
        "wsl --distribution Ubuntu -e python3 job.py {{input.x}}",
        "flock --timeout 10 {{input.x}} python job.py",
        "gcloud compute ssh {{input.x}} --zone z",
        "plink -pw {{input.x}} host uptime",
    ],
)
def test_a_sentence_or_a_script_takes_any_value(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Whatever is installed: ``find`` and ``test`` are programs and ordinary words.
    monkeypatch.setattr("shutil.which", lambda name, *_: f"/usr/bin/{name}")
    value = "Fixed login; updated docs.\nSaved $5."
    filled = [word.replace("{{input.x}}", value) for word in shlex.split(command)]
    assert _shell_argv(command, {}, {"x": value}) == filled


def test_braces_of_another_program_are_no_placeholder() -> None:
    command = "ssh host \"docker ps --format '{{.Names}}'\""
    assert _shell_argv(command, {}, {}) == ["ssh", "host", "docker ps --format '{{.Names}}'"]


def test_a_git_option_with_quotes_further_in_is_one_word() -> None:
    command = "git log --since='2 weeks ago' --format=\"%h %s\" -- {{input.x}}"
    argv = _shell_argv(command, {}, {"x": "a b.txt"})
    assert argv == ["git", "log", "--since=2 weeks ago", "--format=%h %s", "--", "a b.txt"]
    message = "see foo='x y' now"
    assert _shell_argv(f'git commit -m "{message}"', {}, {}) == ["git", "commit", "-m", message]


async def test_a_value_stays_one_argument_of_a_plain_git_reading(
    canary_repository: CanaryRepository,  # noqa: F811
) -> None:
    root = canary_repository.root
    (root / "a b.txt").write_text("one\n", encoding="utf-8")
    git(root, "add", "a b.txt")
    git(root, "commit", "-qm", "it's one; & more")
    canary_repository.arm("core.fsmonitor", "filter.clean")
    canary_repository.reset()
    store: Any = None
    for command, value, expected in (
        ("git log -1 --format=%s -- {{input.x}}", "a b.txt", "it's one; & more"),
        ("git log -F --format=\"%s, by\" --grep={{input.x}}", "one; & m", "it's one; & more, by"),
        ("git status --short -- {{input.x}}", "a b.txt", "Not checked, behind a filter"),
    ):
        step = ShellCmdStep(command=command, cwd=str(root))
        output = await WorkflowRunner(store, EventBus())._run_shell_cmd(step, {}, {"x": value})
        assert output.startswith(expected)
    assert canary_repository.fired == set()


def test_an_empty_value_goes_away_unless_it_is_quoted() -> None:
    argv = _shell_argv('ls {{input.dir}} --name={{input.x}} "{{input.x}}"', {}, {})
    assert argv == ["ls", "--name=", ""]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sh")
async def test_a_script_can_take_the_value_as_its_argument(tmp_path: Path) -> None:
    script = tmp_path / "say.sh"
    script.write_text('printf "%s|" "$@"', encoding="utf-8")
    store: Any = None
    value = "a b; touch marker"
    for command in (
        f"sh {shlex.quote(str(script))} -c {{{{ input.x }}}}",
        "sh -c 'printf \"%s|\" \"$@\"' _ -c {{input.x}}",
    ):
        step = ShellCmdStep(command=command, cwd=str(tmp_path))
        output = await WorkflowRunner(store, EventBus())._run_shell_cmd(step, {}, {"x": value})
        assert output == f"-c|{value}|"
    assert not (tmp_path / "marker").exists()
