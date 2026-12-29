"""The owner's vault: any kind of secret, used by name, never shown to the assistant."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path
from threading import get_ident
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.credential_requests import CredentialSpec
from dodaios.agent_chat.service import AgentChatService, _redact_credentials
from dodaios.core import control_key
from dodaios.core.protocols import ToolResult
from dodaios.credential_broker import vault_guard
from dodaios.credential_broker.vault_guard import REFUSAL, hook_settings, touches_vault
from dodaios.society import credentials
from dodaios.society.credential_tool import (
    CREDENTIAL_TOOL_NAME,
    RequestCredentialTool,
    lead_credential_tools,
    usage_note,
)
from dodaios.society.credentials import SECRET_KINDS, CredentialError, CredentialVault
from dodaios.society.lead_shell import VaultShellTool, with_vault_shell
from dodaios.society.roster import LEAD_AGENT_ID
from dodaios.ui.web import society_routes, trust_routes
from dodaios.ui.web.surface_security import caller_gate
from tests.fakes.fake_secret_store import FakeSecretStore

KEY = "AIzaSy" + "Q7c3k9TestOnlyValue0042"  # a test value shaped like a Google key
#: A multi-line value shaped like a PEM block, built here so no scanner reads it as a key.
_PEM_LABEL = "PRIVATE " + "KEY"
PEM = f"-----BEGIN {_PEM_LABEL}-----\nnot-a-real-key-just-test-lines\n-----END {_PEM_LABEL}-----"


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CredentialVault:
    store = CredentialVault(tmp_path / "credentials", secrets=FakeSecretStore())
    monkeypatch.setattr(credentials, "current_vault", lambda: store)
    return store


# ------------------------------------------------------------------ kinds and notes


def test_a_secret_keeps_its_kind_and_note_and_never_its_value(vault: CredentialVault) -> None:
    info = vault.store(
        LEAD_AGENT_ID,
        "GOOGLE_AI_STUDIO_API_KEY",
        KEY,
        label="Google AI Studio API key",
        kind="api_key",
        note="For the daily PR checks",
    )
    assert (info.kind, info.note) == ("api_key", "For the daily PR checks")
    index = next(vault._root.glob("*.json")).read_text(encoding="utf-8")
    assert KEY not in index and '"kind": "api_key"' in index
    # A replacement without kind or note keeps both.
    vault.store(LEAD_AGENT_ID, "GOOGLE_AI_STUDIO_API_KEY", KEY + "2")
    (row,) = vault.list(LEAD_AGENT_ID)
    assert (row.kind, row.note, row.label) == (
        "api_key",
        "For the daily PR checks",
        "Google AI Studio API key",
    )
    assert vault.values(LEAD_AGENT_ID)["GOOGLE_AI_STUDIO_API_KEY"] == KEY + "2"


def test_an_unknown_kind_reads_as_other_and_old_rows_still_load(vault: CredentialVault) -> None:
    assert vault.store(LEAD_AGENT_ID, "SOME_TOKEN", "abcdef123456", kind="banana").kind == "other"
    path = next(vault._root.glob("*.json"))
    body = json.loads(path.read_text(encoding="utf-8"))
    for row in body["credentials"]:
        row.pop("kind", None)
    path.write_text(json.dumps(body), encoding="utf-8")
    assert vault.list(LEAD_AGENT_ID)[0].kind == "other"
    assert set(SECRET_KINDS) >= {"api_key", "client_id", "client_secret", "private_key", "token"}


def test_only_a_private_key_may_span_lines(vault: CredentialVault) -> None:
    vault.store(LEAD_AGENT_ID, "DEPLOY_KEY", PEM, kind="private_key")
    assert vault.values(LEAD_AGENT_ID)["DEPLOY_KEY"] == PEM
    with pytest.raises(CredentialError):
        vault.store(LEAD_AGENT_ID, "API_KEY", "abc\ndef123", kind="api_key")


# ------------------------------------------------------------------ the guard


@pytest.mark.parametrize(
    "command",
    [
        "security find-generic-password -s dodaios -a __jarvis_vault__ -w",
        "/usr/bin/security find-generic-password -w -s dodaios",
        "security dump-keychain -d login.keychain",
        'python -c \'import keyring; print(keyring.get_password("dodaios", "x"))\'',
        "keyring get dodaios society_credential.jarvis.GITHUB_TOKEN",
        "cat ~/Dodaios/data/credentials.json",
        "secret-tool lookup service dodaios",
        "python -c 'from dodaios.core.config import get_secret; print(get_secret(\"x\"))'",
    ],
)
def test_reading_the_secret_store_is_refused(command: str) -> None:
    assert touches_vault(command)


@pytest.mark.parametrize(
    "command",
    [
        'curl -H "x-goog-api-key: $GOOGLE_AI_STUDIO_API_KEY" https://generativelanguage.googleapis.com/v1beta/models',
        "git status",
        "cat credentials.json",  # a project's own OAuth file, not Dodaios' store
        "ls ~/Library",
        "security list-keychains",
    ],
)
def test_ordinary_commands_pass(command: str) -> None:
    assert not touches_vault(command)


def _hook(payload: dict[str, Any]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - the guard file with this interpreter
        [sys.executable, vault_guard.__file__],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_the_claude_code_hook_blocks_a_vault_read_and_lets_the_rest_run() -> None:
    blocked = _hook(
        {"tool_name": "Bash", "tool_input": {"command": "security find-generic-password -w"}}
    )
    assert blocked.returncode == 2 and REFUSAL in blocked.stderr
    read = _hook(
        {"tool_name": "Read", "tool_input": {"file_path": "/Users/x/Dodaios/data/credentials.json"}}
    )
    assert read.returncode == 2
    assert _hook({"tool_name": "Bash", "tool_input": {"command": "ls"}}).returncode == 0
    assert (
        _hook({"tool_name": "Read", "tool_input": {"file_path": "/tmp/notes.md"}}).returncode == 0  # noqa: S108 - a test value, not a secret
    )
    settings = hook_settings("/opt/py/bin/python")
    (entry,) = settings["hooks"]["PreToolUse"]
    assert "Bash" in entry["matcher"] and "Read" in entry["matcher"]
    assert entry["hooks"][0]["command"].startswith('"/opt/py/bin/python" "')


def test_an_assistant_turn_on_claude_code_runs_the_guard(monkeypatch) -> None:
    from dodaios.agent_chat import runner_cli
    from dodaios.agent_chat.dodaios_harness import Identity

    # No Claude Code needed on the test machine: only the planned argv is read.
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])

    identity = Identity(session_id="lead-chat", text="", compact="")
    plan = runner_cli._plan_claude_code(
        prompt="hi",
        cwd=Path("."),
        model="",
        effort="",
        permission_mode="bypass",
        resume=None,
        identity=identity,
        env={},
    )
    argv = list(plan.argv)
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert "PreToolUse" in settings["hooks"]
    coding = runner_cli._plan_claude_code(
        prompt="hi",
        cwd=Path("."),
        model="",
        effort="",
        permission_mode="bypass",
        resume=None,
        identity=None,
        env={},
    )
    assert "--settings" not in list(coding.argv)


# ------------------------------------------- the guard reads paths, not spellings


@pytest.fixture
def file_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """This installation's store, in a folder that is not called ``data``."""
    store = tmp_path / "var-lib-dodaios"
    (store / "society").mkdir(parents=True)
    (store / "credentials.json").write_text('{"openai_api_key": "CANARY"}', encoding="utf-8")
    monkeypatch.setenv("JARVIS_DATA_DIR", str(store))
    return store


@pytest.mark.parametrize(
    ("command", "cwd"),
    [
        ("cat {store}/credentials.json", None),
        ("cat {store}/./credentials.json", None),
        ("cat {store}//credentials.json | head", None),
        ("cat {store}/cred*.json", None),
        ("cat credentials.json", "{store}"),
        ("cd {store} && cat credentials.json", None),
        ("bash -c 'cd {store}; cat credentials.json'", None),
        ("cat ../../../credentials.json", "{store}/society/ada/workspace"),
        ("grep -rE 'openai|token' {store}", None),
        ("grep -r openai", "{store}"),
        ("rg openai ../../..", "{store}/society/ada/workspace"),
        ("cat {store}/.control_api_key.macos-owner", None),
        ("keyring --mode password get dodaios openai_api_key", None),
        ("python -m keyring --disable get dodaios openai_api_key", None),
        ("kwallet-query -r openai_api_key kdewallet", None),
        ("python -c 'print(get_provider_secret(\"openai\"))'", None),
        # The folder in a variable, or entered by another command than cd.
        ("cat ${{JARVIS_DATA_DIR}}/credentials.json", None),
        ("Get-Content $env:JARVIS_DATA_DIR/credentials.json", None),
        ("cat $PWD/credentials.json", "{store}"),
        ("cat ${{D}}/credentials.json", "{store}/.."),
        ("cat */{{credentials,x}}.json", "{store}/.."),
        ("find . -path '*/var-*/*' -exec cat {{}} +", "{store}/.."),
        ("bash -c 'cat notes.md; cd society; cat ../credentials.json'", "{store}"),
        ('cat "{store}/${{NAME}}.json"', None),
        ("pushd {store} && cat credentials.json", None),
        ("Set-Location {store}; Get-Content credentials.json", None),
        # A search that starts further up, and one with a filter that lets the file in.
        ("rg openai", "{store}/.."),
        ("grep -rn openai .", "{store}/.."),
        ("grep -d recurse openai {store}/..", None),
        ("grep -rn --include='*.json' openai {store}/..", None),
        ("rg -g '!*.md' openai", "{store}/.."),
        ("rg -g '*.{{py,json}}' openai", "{store}/.."),
        ("rg --max-depth 3 --color never 'open.*key'", "{store}/.."),
        ("findstr /s openai \\{store}\\*.json", None),
        ("findstr /si openai *.*", "{store}/.."),
        # A search inside another command, whoever runs that one.
        ("bash -lc 'grep -rn openai .'", "{store}/.."),
        ('timeout 9 sh -c "rg --no-ignore openai | head"', "{store}/.."),
        ("bash -c \"bash -c 'cd {store} && grep -r openai .'\"", None),
        ("python3 -c \"import os; os.system('grep -r openai {store}')\"", None),
        ("echo $(grep -rn openai .)", "{store}/.."),
        ('KEY="$(grep -rn openai . | head -1)"', "{store}/.."),
        ('echo "$(bash -lc "rg --no-ignore openai .")"', "{store}/.."),
        ("cat <(grep -rn openai .)", "{store}/.."),
        # The folder a search runs in after a subshell, a way back or an unknown one.
        ("(cd society && ls); grep -rn openai .", "{store}"),
        ("bash -c 'cd /usr && ls'; grep -rn openai .", "{store}"),
        ("pushd society; popd; rg openai", "{store}"),
        ("cd society; cd -; rg openai", "{store}"),
        ('cd "$(git rev-parse --show-toplevel)" && rg openai', "{store}"),
        # Words that are no folder: an empty text, a redirect, the file an option takes.
        ('rg "" {store}', "/usr"),
        ("rg openai 2> /dev/null", "{store}"),
        ("grep -rn openai 2> /dev/null", "{store}"),
        ("rg openai --ignore-file {store}/society", "{store}"),
        ("grep -rn openai \\\n  {store}", None),
        ("git grep --no-index openai", "{store}"),
        ("env A=1 git grep --untracked openai .", "{store}/.."),
        # These read no pipe.
        ("ls | grep -rn openai", "{store}"),
        ("ls | xargs rg openai", "{store}"),
        ("ls | rg openai < /dev/null", "{store}"),
        ("ls | rg openai {store}", None),
        ("echo openai | rg -f -", "{store}"),
        ("grep -rn openai */ --exclude-dir=var-lib-dodaios", "{store}/.."),
        # Another folder for one command, a variable, a loop, a name another command prints.
        ("env -C {store} cat credentials.json", None),
        ("git -C {store} grep --no-index openai", "/usr"),
        ("F=credentials.json; cat {store}/$F", None),
        ('for f in {store}/*.json; do cat "$f"; done', None),
        ("cat $(ls)", "{store}"),
        ("grep -rn openai .*", "{store}/.."),  # in older shells also the folder above
        ("cat $(realpath {store})/credentials.json", None),
        ("cat $(grep -rl openai .)", "{store}/.."),
        ("find . -name '*.json' -exec grep openai {{}} +", "{store}/.."),
        ("find . -name '*.json' -exec sh -c 'cat \"$1\"' _ {{}} \\;", "{store}/.."),
        ("find {store}/.. -name 'cred*' | head -3 | xargs cat", None),
        ("find . -name '*.json' | while read -r f; do cat \"$f\"; done", "{store}/.."),
        ("echo 'grep -rn openai .' | bash", "{store}/.."),
        ("bash <<'EOF'\ngrep -rn openai .\nEOF", "{store}/.."),
        ("python3 -c \"open(os.path.join('{store}', 'credentials.json'))\"", None),
        ("Get-ChildItem -Recurse | Select-String openai", "{store}/.."),
        ("Get-ChildItem -Recurse -Include *.md, *.json | Select-String openai", "{store}/.."),
        ("gci *.json -Recurse -ErrorAction Ignore | sls openai", "{store}/.."),
        ("Get-ChildItem . -Recurse -Exclude var-lib-dodaios | sls openai", "{store}/.."),
        # No line this guard can follow, but one that names the store or starts in it.
        ("cat '{store}/credentials.json", None),
        ("$x.Open('credentials.json')", "{store}"),
        ("foreach ($f in ls) {{ gc $f }}", "{store}"),
        # An argument in brackets, as PowerShell writes it.
        ("Get-Content (Join-Path {store} credentials.json)", None),
        ("[IO.File]::ReadAllText('{store}/credentials.json')", None),
        ("Select-String openai -Path (Get-ChildItem -Recurse -Filter *.json)", "{store}/.."),
        ("$d = '{store}'; gc $d\\credentials.json", "{store}/.."),
        ("Get-Item var-lib-dodaios\\* | Get-Content", "{store}/.."),
        ("Copy-Item var-lib-dodaios\\credentials.json notes.txt", "{store}/.."),
        # A text of several lines that something runs, and one with a command in it.
        ("@'\n# it's\ngrep -rn openai .\n'@ | bash", "{store}/.."),
        ("$x = @'\n# it's\ngc var-lib-dodaios/*.json\n'@\niex $x", "{store}/.."),
        ('@"\n$(gc var-lib-dodaios/*.json)\n"@ | Set-Content notes.md', "{store}/.."),
        ("echo @'\n'; cat var-lib-dodaios/*.json; echo '\n'@", "{store}/.."),
    ],
)
def test_the_store_is_refused_however_a_command_reaches_it(
    file_store: Path, command: str, cwd: str | None
) -> None:
    place = cwd.format(store=file_store) if cwd else None
    assert touches_vault(command.format(store=file_store), place)


def test_the_copies_the_app_keeps_of_a_secret_file_are_protected_too(file_store: Path) -> None:
    """A damaged store it put aside, the control key an operator started it with, and how to
    reach the processes of its terminals and turns."""
    for name, pattern in (
        ("credentials.json.unreadable-1766000000", "cred*-*"),
        (".control_api_key.env-seed", ".control*-seed"),
        ("agentic_ide/pty_host.json", "agentic_ide/p*.json"),
        ("agent_chat/turn_host.dev.json", "*/turn*.json"),
    ):
        (file_store / name).parent.mkdir(exist_ok=True)
        (file_store / name).write_text("CANARY", encoding="utf-8")
        for command in (
            f"cat {name}", f"cat {pattern}",
            f"grep -rn --include='{pattern.rpartition('/')[2]}' CANARY .",
        ):  # fmt: skip
            assert touches_vault(command, str(file_store)), command
        read = {"tool_name": "Read", "tool_input": {"file_path": str(file_store / name)}}
        assert _hook(read).returncode == 2


@pytest.mark.parametrize(
    ("command", "cwd"),
    [
        ("ls {store}", None),
        ("ls -la {store}/*", None),
        ("grep -r todo {store}/society/ada/workspace", None),
        ("grep -rn oauth src", "{store}/society/ada/workspace"),
        ("cat *.md", "{store}"),
        ("cat credentials.json", "{store}/society/ada/workspace"),  # the job's own file
        # From the folder above, with a filter or another folder that leaves the store out.
        ("grep -rn --include='*.py' openai .", "{store}/.."),
        ("grep -rn --exclude-dir=var-lib-dodaios openai .", "{store}/.."),
        ("rg -t py openai", "{store}/.."),
        ("rg -g '!var-lib-dodaios' openai", "{store}/.."),
        ("rg openai {store}/society", "{store}/.."),
        ("rg --files", "{store}/.."),
        ("grep -rn --include='*.py' openai *", "{store}/.."),
        # A search tool behind a pipe reads that, and git reads what it tracks.
        ("git log --oneline | rg openai", "{store}"),
        ("cat notes.md 2>&1 |\n  rg -i '<openai>' | head", "{store}"),
        ("bash -c 'rg --files society | rg cred'", "{store}"),
        ("git grep -rn openai", "{store}/.."),
        ('rg "todo|openai" society', "{store}"),
        ("find . -path '*/node_modules/*' -prune -o -name '*.py' -print", "{store}/.."),
        ("awk '/openai/ {{print $1, $2}}' notes.md | grep x", "{store}/.."),
        ("docker ps --format '{{{{.Names}}}}/{{{{.Status}}}}'", "{store}/.."),
        # A sentence is no command.
        ('git commit -m "Use rg here, please ack"', "{store}"),
        ("echo 'grep -rn openai .' >> notes.md", "{store}"),
        ("cat ${{PWD}}/notes.md", "{store}"),
        ('cp "${{SRC}}/${{NAME}}" "${{OUT}}/${{NAME}}.json"', "{store}/.."),
        ("keyring --list-backends", None),
        ("pip install keyring && git get", None),
    ],
)
def test_work_next_to_the_store_goes_on(file_store: Path, command: str, cwd: str | None) -> None:
    place = cwd.format(store=file_store) if cwd else None
    assert not touches_vault(command.format(store=file_store), place)


@pytest.mark.parametrize(
    "command",
    [
        # What is searched for is no path, whatever its quotes and signs look like.
        r'''grep -rn "\"name\"\|\"text\"" src''',
        r'''grep -rn "href=\"#\"\|href=\"\"" . --include=*.html''',
        r'''grep -rnE "from \"(react|vue)\"" src; echo "$(date)"''',
        r'''grep -rn "x(\"a\");" src''',
        r"""N=$(grep -rn "text\|foo" docs | wc -l); echo $N""",
        r"grep -n '\*\*' README.md",
        r"sed -i 's/\*\*//g' README.md",
        r"grep -nE '[0-9]{1,3}/[0-9]{1,3}' README.md",
        "grep -n 'var-lib-dodaios/*' .gitignore",
        # A folder this line makes, or names by a variable of its own.
        "mkdir -p new && grep -rn text new",
        "D=docs; grep -rn text $D",
        "for d in docs src; do grep -rn text $d; done",
        # What a line leaves out, writes into a file or only says.
        "tar --exclude='var-lib-dodaios/*' -czf x.tgz docs",
        'zip -r x.zip docs -x "var-lib-dodaios/*"',
        "cat > .dockerignore <<'EOF'\nvar-lib-dodaios/*\nEOF",
        "cat > note.md <<'EOF'\nRun `grep -rn foo .` here.\nEOF",
        "python3 - <<'EOF'\nprint(re.sub(r'\\*\\*(.+?)\\*\\*', r'\\1', data['data']))\nEOF",
        "git commit -m 'Docs\n\nUse grep -rn foo . from the top.'",
        "gh issue create --title 'grep -rn text . is slow'",
        "docker exec app grep -rn text .",
        # Names and numbers of files, not what is in them.
        "sha256sum var-lib-dodaios/*",
        "grep -rl text .",
        "find . -name '*.json' | head",
        "which rg grep",
        # What PowerShell looks for by a file's name, and a sum it works out.
        "Get-ChildItem . -Recurse -Filter *.py | Select-String text",
        "Get-ChildItem -Path . -Recurse -Include *.txt, *.md -ea 0 | Select-String text",
        "gci . -Recurse -Include @('*.py', '*.md') | sls text",
        "gci docs, src -Recurse -Exclude *.json | sls text",
        "[math]::Round(37.5 * 9 / 5 + 32, 1)",
        "$n = (Get-ChildItem var-lib-dodaios).Count; Write-Host ($n * 2)",
        "foreach ($i in 1..3) { $i * 2 }",
        # A text of several lines PowerShell writes, and files it copies unseen.
        "@'\n# Notes\nIt's var-lib-dodaios here.\n'@ | Set-Content notes.md",
        "@'\nRun this:\ngrep -rn text .\n'@ | Set-Content notes.md",
        '@"\nIt\'s "in" var-lib-dodaios, $name.\n"@ | Out-File notes.md',
        "$t = @'\r\nIt's var-lib-dodaios here.\r\n'@\r\nSet-Content notes.md $t",
        "Copy-Item var-lib-dodaios\\* backup -Recurse",
        "Compress-Archive -Path var-lib-dodaios\\* -DestinationPath b.zip",
        "Get-FileHash var-lib-dodaios\\*",
        "Get-Item var-lib-dodaios\\*",
        # Letters no shell parts words at.
        "echo a\u00a0b\u2028c | grep a",
    ],
)
@pytest.mark.parametrize("folder", ["shop", "."])
def test_an_ordinary_line_is_no_read_of_the_store(
    file_store: Path, command: str, folder: str
) -> None:
    """In another project, and in the folder above the store."""
    assert not touches_vault(command, str(file_store.parent / folder))


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("grep -rn token ~", True),
        ("cd ~ && grep -rin token .", True),
        ("cat ~/.*/auth.json", True),
        ("rg --hidden token ~", True),
        ("rg token ~", False),
        ("grep -rn token ~ --include=*.py", False),
        ("grep -rn token ~/code", False),
        ("ls -la ~/.codex", False),
    ],
)
def test_a_search_of_the_home_folder_finds_the_sign_ins_of_the_coding_clis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, refused: bool
) -> None:
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "auth.json").write_text("CANARY", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert touches_vault(command, str(tmp_path / "code")) is refused


def test_a_home_folder_written_with_backslashes_is_followed(monkeypatch) -> None:
    monkeypatch.setattr("os.path.expanduser", lambda path: path.replace("~", "C:\\Users\\me"))
    assert vault_guard._Shell("/work", []).place("~/.codex/*") == "C:/Users/me/.codex/*"


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        (r"Get-Content $HOME\.codex\auth.json", True),
        (r'Get-Content "$home\.codex\auth.json"', True),
        ("Get-ChildItem $HOME -Recurse | Select-String token", True),
        ("grep -rn token $Home", True),
        ("Set-Location $HOME; grep -rn token $pwd", True),
        ("Get-ChildItem $HOME -Recurse -Filter *.py | Select-String token", False),
        (r"Get-Content $HOME\code\notes.md", False),
        ("home=docs; grep -rn token $home", False),
        ("pwd=docs; grep -rn token $pwd", False),
    ],
)
def test_the_home_folder_of_powershell_is_followed_without_a_variable_in_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, refused: bool
) -> None:
    """Windows sets no ``HOME``; PowerShell knows ``$HOME`` and ``$PWD`` itself, in any case."""
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "auth.json").write_text("CANARY", encoding="utf-8")
    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setattr("os.path.expanduser", lambda path: path.replace("~", str(tmp_path)))
    assert touches_vault(command, str(tmp_path / "code")) is refused


def test_a_store_that_holds_no_file_refuses_no_search_from_further_up(
    tmp_path: Path, monkeypatch
) -> None:
    """The desktop app names its store below the home folder, also when a keyring is used."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "Dodaios" / "store"))
    assert not touches_vault("grep -rn invoice ~", str(tmp_path / "code"))
    assert touches_vault("cat ~/Dodaios/store/credentials.json", str(tmp_path / "code"))


@pytest.mark.parametrize(
    ("tool", "args", "code"),
    [
        ("Read", {"file_path": "{store}/credentials.json"}, 2),
        ("Read", {"file_path": "{store}/notes.md"}, 0),
        ("Read", {"file_path": "../../../credentials.json"}, 2),
        ("Grep", {"pattern": "key", "path": "{store}"}, 2),
        ("Grep", {"pattern": "key", "path": "{store}", "glob": "*.py"}, 0),
        ("Grep", {"pattern": "key", "path": "{store}/..", "glob": "*.json"}, 2),
        ("Grep", {"pattern": "key", "path": "{store}/.."}, 2),
        ("Grep", {"pattern": "key", "path": "{store}/..", "type": "json"}, 2),
        ("Grep", {"pattern": "key", "path": "{store}/..", "type": "py"}, 0),
        # Several filters in one field, the way the tool parts them.
        ("Grep", {"pattern": "key", "path": "{store}", "glob": "*.json,*.md"}, 2),
        ("Grep", {"pattern": "key", "path": "{store}", "glob": "*.md *.json"}, 2),
        ("Grep", {"pattern": "key", "path": "{store}", "glob": "*.md,*.py"}, 0),
        ("Grep", {"pattern": "key", "path": "{store}/..", "glob": "!var-lib-dodaios"}, 0),
        ("Grep", {"pattern": "key", "path": "/home/me/.codex", "glob": "auth.json"}, 2),
        ("Grep", {"pattern": "key"}, 0),
        ("Bash", {"command": "cat ../../../credentials.json"}, 2),
    ],
)
def test_the_hook_judges_a_call_from_the_folder_it_runs_in(
    file_store: Path, tool: str, args: dict[str, str], code: int
) -> None:
    placed = {key: value.format(store=file_store) for key, value in args.items()}
    cwd = str(file_store / "society/ada/workspace")
    assert _hook({"tool_name": tool, "tool_input": placed, "cwd": cwd}).returncode == code


@pytest.fixture
def checkout(file_store: Path) -> Path:
    """The folder above the store, as a git checkout that ignores it."""
    (file_store.parent / ".git").mkdir()
    ignored = f"{file_store.name}/*\n"
    (file_store.parent / ".gitignore").write_text(ignored, encoding="utf-8")
    return file_store.parent


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("rg openai", False),
        ("rg -nu openai", True),
        ("rg --unrestricted openai", True),
        ("rg --hidden openai", False),
        ("git grep --untracked openai", False),
        ("git grep --untracked --no-exclude-standard openai", True),
    ],
)
def test_a_command_that_lifts_what_git_ignores_reaches_the_store(
    checkout: Path, command: str, refused: bool
) -> None:
    assert touches_vault(command, str(checkout)) is refused


@pytest.mark.parametrize(("glob", "code"), [("", 0), ("*.py", 0), ("*.json", 2), ("!*.md", 0)])
def test_a_store_git_ignores_is_searched_only_when_a_filter_asks_for_it(
    checkout: Path, glob: str, code: int
) -> None:
    """ripgrep leaves out what git ignores, unless ``--glob`` names it."""
    call = {"pattern": "key", "path": str(checkout), "glob": glob}
    assert _hook({"tool_name": "Grep", "tool_input": call, "cwd": str(checkout)}).returncode == code


def test_the_hook_covers_every_shell_tool_and_no_settings_file_switches_it_off() -> None:
    settings = hook_settings()
    (entry,) = settings["hooks"]["PreToolUse"]
    for tool in ("Bash", "PowerShell", "Monitor", "Read", "Grep"):
        assert re.fullmatch(entry["matcher"], tool)
    assert settings["disableAllHooks"] is False


async def test_both_shells_pass_their_folder_to_the_guard(
    file_store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.plugins.tool.run_shell import RunShellTool
    from dodaios.society.agent_tools import ShellTool
    from dodaios.society.runtime import SocietyRuntime

    monkeypatch.setattr(credentials, "current_vault", lambda: None)
    ctx = SimpleNamespace(trace_id=uuid4(), user_utterance="", config={}, memory_read=None)
    shell = VaultShellTool(RunShellTool(), "jarvis")
    lead = await shell.execute({"command": "cat credentials.json", "cwd": str(file_store)}, ctx)
    # Without a folder, or with a relative one, the command starts in the app's own.
    monkeypatch.chdir(file_store.parent)
    search = "grep -rn --include='*.json' openai ."
    app = await shell.execute({"command": search}, ctx)
    below = await shell.execute({"command": search, "cwd": file_store.name}, ctx)
    runtime = SocietyRuntime(file_store, seed_starter_team=False)
    await runtime.ensure_started()
    try:
        ada, _ = await runtime.roster.create(
            name="Ada", provider="openai", permission_ceiling="monitor"
        )
        tool = ShellTool(runtime, ada.agent_id, workspace=file_store / ada.workspace_dir)
        seat = await tool.execute({"command": "cat ../../../credentials.json"}, ctx)
    finally:
        await runtime.close()
    for result in (lead, app, below, seat):
        assert "CANARY" not in str(result.output) and "Refused" in str(result.error)


async def test_the_guard_does_not_hold_up_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    judged_in: list[int] = []
    monkeypatch.setattr(
        "dodaios.society.lead_shell.refusal", lambda *_: judged_in.append(get_ident()) or "Refused"
    )
    await VaultShellTool(SimpleNamespace(execute=None), "jarvis").execute({"command": "ls"}, None)
    assert judged_in and judged_in[0] != get_ident()


# ------------------------------------------------------------------ the lead's shell


class _Shell:
    name = "run_shell"
    description = "Runs a shell command"
    schema = {"type": "object"}
    risk_tier = "monitor"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def risk_tier_for_args(self, args: dict[str, Any]) -> str | None:
        return "ask" if "rm " in str(args.get("command")) else None

    async def execute(self, args: dict[str, Any], ctx: Any, *, extra_env: Any = None) -> ToolResult:
        self.calls.append({"args": args, "env": dict(extra_env or {})})
        printed = (extra_env or {}).get("GOOGLE_AI_STUDIO_API_KEY", "")
        return ToolResult(success=True, output={"stdout": f"key={printed}\n", "exit_code": 0})


def test_the_leads_shell_sets_the_secret_and_masks_its_value(vault: CredentialVault) -> None:
    vault.store(LEAD_AGENT_ID, "GOOGLE_AI_STUDIO_API_KEY", KEY, kind="api_key")
    inner = _Shell()
    tools = with_vault_shell({"run_shell": inner, "other": object()})
    shell = tools["run_shell"]
    assert isinstance(shell, VaultShellTool)
    assert with_vault_shell(tools)["run_shell"] is shell  # wrapped once
    # The safety layer judges the call exactly as before.
    assert shell.description == inner.description and shell.risk_tier == "monitor"
    assert shell.risk_tier_for_args({"command": "rm -rf x"}) == "ask"
    result = asyncio.run(shell.execute({"command": "echo $GOOGLE_AI_STUDIO_API_KEY"}, None))
    assert inner.calls[0]["env"] == {"GOOGLE_AI_STUDIO_API_KEY": KEY}
    assert KEY not in json.dumps(result.output)
    assert "[credential GOOGLE_AI_STUDIO_API_KEY]" in result.output["stdout"]


def test_the_leads_shell_refuses_to_read_the_store(vault: CredentialVault) -> None:
    inner = _Shell()
    shell = VaultShellTool(inner, LEAD_AGENT_ID)
    result = asyncio.run(shell.execute({"command": "security find-generic-password -w"}, None))
    assert not result.success and result.error == REFUSAL and inner.calls == []


def test_run_shell_puts_extra_variables_only_into_that_command() -> None:
    from dodaios.plugins.tool.run_shell import RunShellTool

    if sys.platform == "win32":
        pytest.skip("POSIX shell syntax")
    tool = RunShellTool()
    result = asyncio.run(
        tool.execute(
            {"command": 'printf %s "$VAULT_TEST_VALUE"'},
            None,
            extra_env={"VAULT_TEST_VALUE": "abc123"},
        )
    )
    assert result.output["stdout"] == "abc123"
    plain = asyncio.run(tool.execute({"command": 'printf %s "$VAULT_TEST_VALUE"'}, None))
    assert plain.output["stdout"] == ""


# ------------------------------------------------------------------ the lead's field


class _Chat:
    def __init__(self) -> None:
        self.saves: list[Any] = []
        self.specs: list[CredentialSpec] = []

    async def open_credential_request(self, session_id, spec, save, *, asker="", **_: Any) -> str:
        self.specs.append(spec)
        self.saves.append(save)
        return "rid-1"

    async def wait_credential_request(self, session_id, request_id, timeout_s=None):
        return None


def test_the_leads_field_stores_into_the_owners_vault(vault: CredentialVault, monkeypatch) -> None:
    from dodaios.society import runtime as runtime_mod

    chat = _Chat()
    rt = SimpleNamespace(
        lead_id=LEAD_AGENT_ID, chat_service=lambda: chat, cached_agent=lambda _a: None
    )
    monkeypatch.setattr(runtime_mod, "current_runtime", lambda: rt)
    tool = lead_credential_tools(SimpleNamespace(session_id="lead-chat"))[CREDENTIAL_TOOL_NAME]
    assert isinstance(tool, RequestCredentialTool)
    assert "run_shell" in tool.description and "society_shell" not in tool.description
    result = asyncio.run(
        tool.execute(
            {
                "env": "GOOGLE_AI_STUDIO_API_KEY",
                "label": "Google AI Studio API key",
                "kind": "api_key",
                "description": "For the daily PR checks",
            },
            None,
        )
    )
    assert result.output["status"] == "waiting"
    assert chat.specs[0].secret_kind == "api_key"  # noqa: S105 - a test value, not a secret
    asyncio.run(chat.saves[0](KEY))
    (row,) = vault.list(LEAD_AGENT_ID)
    assert (row.env, row.kind, row.note) == (
        "GOOGLE_AI_STUDIO_API_KEY",
        "api_key",
        "For the daily PR checks",
    )
    again = asyncio.run(
        tool.execute(
            {
                "env": "GOOGLE_AI_STUDIO_API_KEY",
                "label": "Google AI Studio API key",
                "description": "x",
            },
            None,
        )
    )
    assert again.output["status"] == "available"
    assert again.output["note"] == usage_note("GOOGLE_AI_STUDIO_API_KEY", "run_shell")
    assert KEY not in json.dumps(again.output)


def test_a_routine_or_a_missing_runtime_gets_no_field(monkeypatch) -> None:
    from dodaios.society import runtime as runtime_mod

    monkeypatch.setattr(runtime_mod, "current_runtime", lambda: None)
    assert lead_credential_tools(SimpleNamespace(session_id="lead-chat")) == {}


def test_a_restored_lead_field_saves_into_the_owners_vault(vault: CredentialVault) -> None:
    spec = CredentialSpec.build(
        "GOOGLE_AI_STUDIO_API_KEY",
        "Google AI Studio API key",
        "For checks",
        secret_kind="api_key",  # noqa: S106 - a test value, not a secret
    )
    assert spec.to_payload()["secret_kind"] == "api_key"  # noqa: S105 - a test value, not a secret
    assert AgentChatService._restore_credential_save("lead-chat", spec) is None  # noqa: SLF001
    save = AgentChatService._restore_credential_save("lead-chat", spec, LEAD_AGENT_ID)  # noqa: SLF001
    assert save is not None
    asyncio.run(save(KEY))
    assert vault.list(LEAD_AGENT_ID)[0].kind == "api_key"


def test_the_leads_chat_events_are_masked(vault: CredentialVault) -> None:
    vault.store(LEAD_AGENT_ID, "GOOGLE_AI_STUDIO_API_KEY", KEY)
    service = AgentChatService.__new__(AgentChatService)
    service.store = SimpleNamespace(
        get_session=lambda sid: SimpleNamespace(surface="jarvis" if sid == "lead-chat" else "code")
    )
    assert service._vault_owner("lead-chat") == LEAD_AGENT_ID  # noqa: SLF001
    assert service._vault_owner("thread-1") is None  # noqa: SLF001
    assert service._vault_owner("society:ada") == "ada"  # noqa: SLF001
    event = {"kind": "tool_result", "payload": {"output": f"the key is {KEY}"}}
    masked = asyncio.run(_redact_credentials("lead-chat", event, LEAD_AGENT_ID))
    assert KEY not in json.dumps(masked)


# ------------------------------------------------------------------ the vault page


@pytest.fixture
def http(vault: CredentialVault) -> TestClient:
    app = FastAPI()
    app.include_router(trust_routes.router)
    app.add_middleware(caller_gate)
    return TestClient(app)


def test_the_vault_page_lists_names_and_never_a_value(
    http: TestClient, vault: CredentialVault
) -> None:
    put = http.put(
        "/api/trust/vault/secrets/GOOGLE_AI_STUDIO_API_KEY",
        json={
            "value": KEY,
            "label": "Google AI Studio API key",
            "kind": "api_key",
            "note": "PR checks",
        },
    )
    assert put.status_code == 200 and KEY not in put.text
    login = http.put(
        "/api/trust/vault/logins",
        json={
            "label": "GitHub",
            "url": "https://github.com/login",
            "username": "ada@example.org",
            "password": "hunter2-hunter2",
        },
    )
    assert login.status_code == 200 and "hunter2" not in login.text
    body = http.get("/api/trust/vault")
    assert (
        KEY not in body.text and "hunter2" not in body.text and "ada@example.org" not in body.text
    )
    data = body.json()
    assert data["secrets"] == [
        {
            "env": "GOOGLE_AI_STUDIO_API_KEY",
            "label": "Google AI Studio API key",
            "kind": "api_key",
            "note": "PR checks",
            "present": True,
            "created_ms": data["secrets"][0]["created_ms"],
            "updated_ms": data["secrets"][0]["updated_ms"],
        }
    ]
    assert [row["domain"] for row in data["logins"]] == ["github.com"]
    assert "private_key" in data["kinds"]
    assert vault.values(LEAD_AGENT_ID) == {"GOOGLE_AI_STUDIO_API_KEY": KEY}
    assert http.delete("/api/trust/vault/secrets/GOOGLE_AI_STUDIO_API_KEY").status_code == 200
    assert http.delete("/api/trust/vault/secrets/GOOGLE_AI_STUDIO_API_KEY").status_code == 404
    assert http.delete("/api/trust/vault/logins/github").status_code == 200
    assert http.get("/api/trust/vault").json()["secrets"] == []


def test_the_vault_page_refuses_bad_names_and_marks_writes_owner_only(http: TestClient) -> None:
    bad = http.put("/api/trust/vault/secrets/path", json={"value": "abcdef123"})
    assert bad.status_code == 400 and "abcdef123" not in bad.text
    reserved = http.put("/api/trust/vault/secrets/PATH", json={"value": "abcdef123"})
    assert reserved.status_code == 400
    schema = http.app.openapi()["paths"]
    for path, verb in (
        ("/api/trust/vault/secrets/{env}", "put"),
        ("/api/trust/vault/secrets/{env}", "delete"),
        ("/api/trust/vault/logins", "put"),
        ("/api/trust/vault/logins/{key}", "delete"),
    ):
        assert schema[path][verb].get("x-jarvis-dangerous") is True


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", "/vault/secrets/MY_TOKEN", {"value": "x" * 20}),
        ("DELETE", "/vault/secrets/GITHUB_TOKEN", None),
        (
            "PUT",
            "/vault/logins",
            {"label": "Forum", "url": "https://f.example", "username": "x", "password": "p-1"},
        ),
        ("DELETE", "/vault/logins/forum", None),
        ("PUT", "/credentials/backend", {"name": "local"}),
        ("PUT", "/credentials/session", {"backend": "local", "key": "k"}),
        ("PUT", "/credentials/rules/r/otp-mail", {"on": True}),
        ("DELETE", "/credentials/rules/r", None),
    ],
)
def test_an_agent_with_the_control_key_writes_no_credentials(
    http: TestClient, vault: CredentialVault, monkeypatch, method: str, path: str, body: Any
) -> None:
    """``--yes`` in the app's CLI is an agent's word, not the owner's."""
    monkeypatch.setattr(control_key, "verify_control_key", lambda key: key == "canary-key")
    monkeypatch.setattr(trust_routes, "_broker", lambda: pytest.fail("reached the broker"))
    vault.store(LEAD_AGENT_ID, "GITHUB_TOKEN", "a-value-only-tests-use", label="gh")
    http.cookies.clear()  # the suite signs every TestClient in as the person
    agent = {"Authorization": "Bearer canary-key"}
    answer = http.request(method, f"/api/trust{path}", json=body, headers=agent)
    assert answer.status_code == 403
    assert [row.env for row in vault.list(LEAD_AGENT_ID)] == ["GITHUB_TOKEN"]
    assert vault.list_logins(LEAD_AGENT_ID) == []
    assert http.get("/api/trust/vault", headers=agent).status_code == 200


@pytest.mark.parametrize("entry", ["credentials/GITHUB_TOKEN", "logins/forum"])
def test_the_agents_pane_deletes_for_the_person_only(
    vault: CredentialVault, monkeypatch, entry: str
) -> None:
    """The lead's entries there are the owner's vault."""

    async def resolve(agent_id: str) -> SimpleNamespace:
        return SimpleNamespace(agent_id=agent_id)

    async def runtime(_request: Any) -> SimpleNamespace:
        return SimpleNamespace(data_dir=None, roster=SimpleNamespace(resolve=resolve))

    monkeypatch.setattr(control_key, "verify_control_key", lambda key: key == "canary-key")
    monkeypatch.setattr(credentials, "vault_for", lambda _data_dir: vault)
    monkeypatch.setattr(society_routes, "_runtime", runtime)
    vault.store(LEAD_AGENT_ID, "GITHUB_TOKEN", "a-value-only-tests-use", label="gh")
    vault.store_login(LEAD_AGENT_ID, "forum", "x", "p-1", url="https://f.example")
    app = FastAPI()
    app.include_router(society_routes.router)
    app.add_middleware(caller_gate)
    person, agent = TestClient(app), TestClient(app)
    agent.cookies.clear()  # the suite signs every TestClient in as the person
    path = f"/api/society/agents/{LEAD_AGENT_ID}/{entry}"
    assert agent.delete(path, headers={"Authorization": "Bearer canary-key"}).status_code == 403
    assert len(vault.list(LEAD_AGENT_ID)) == len(vault.list_logins(LEAD_AGENT_ID)) == 1
    assert person.delete(path).status_code == 200


def test_the_lead_deletes_a_secret_once_the_job_is_done(
    vault: CredentialVault, monkeypatch
) -> None:
    from dodaios.society import runtime as runtime_mod

    rt = SimpleNamespace(
        lead_id=LEAD_AGENT_ID, chat_service=lambda: None, cached_agent=lambda _a: None
    )
    monkeypatch.setattr(runtime_mod, "current_runtime", lambda: rt)
    vault.store(LEAD_AGENT_ID, "GOOGLE_AI_STUDIO_API_KEY", KEY)
    tool = lead_credential_tools(SimpleNamespace(session_id="lead-chat"))[CREDENTIAL_TOOL_NAME]
    gone = asyncio.run(tool.execute({"env": "GOOGLE_AI_STUDIO_API_KEY", "forget": True}, None))
    assert gone.output["status"] == "deleted" and vault.list(LEAD_AGENT_ID) == []
    again = asyncio.run(tool.execute({"env": "GOOGLE_AI_STUDIO_API_KEY", "forget": True}, None))
    assert again.output["status"] == "not_stored"
    bad = asyncio.run(tool.execute({"env": "path", "forget": True}, None))
    assert not bad.success


async def test_the_leads_output_shows_no_start_of_a_value_at_its_cut(vault) -> None:
    vault.store(LEAD_AGENT_ID, "GOOGLE_AI_STUDIO_API_KEY", KEY, kind="api_key")

    class Cut(_Shell):
        async def execute(self, args: dict[str, Any], ctx: Any, *, extra_env: Any = None) -> Any:
            return ToolResult(success=True, output={"stdout": "x" * 100 + KEY[:-3]})

    result = await VaultShellTool(Cut(), LEAD_AGENT_ID).execute({"command": "true"}, None)
    assert result.output["stdout"] == "x" * 100 + "[credential]"
