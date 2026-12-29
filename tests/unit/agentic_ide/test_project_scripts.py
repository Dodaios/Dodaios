"""Unit tests for dodaios.agentic_ide.project_scripts (F2 dodaios.json / t3.json)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from dodaios.agentic_ide.project_scripts import (
    load_project_scripts,
    run_project_action,
    run_worktree_setup,
)
from dodaios.core import config
from dodaios.core.config import JarvisConfig
from dodaios.setup.wizard import SECRETS


def test_dodaios_json_takes_priority_over_t3_json(tmp_path: Path) -> None:
    (tmp_path / "t3.json").write_text(
        json.dumps({"setup": "echo from-t3", "actions": {"dev": "echo t3-dev"}}),
        encoding="utf-8",
    )
    (tmp_path / "dodaios.json").write_text(
        json.dumps({"setup": ["echo from-dodaios"], "actions": {"dev": "echo dodaios-dev"}}),
        encoding="utf-8",
    )
    cfg = load_project_scripts(tmp_path)
    assert cfg.source == "dodaios.json"
    assert cfg.setup == ("echo from-dodaios",)
    assert len(cfg.actions) == 1
    assert cfg.actions[0].command == "echo dodaios-dev"


def test_t3_json_fallback_when_dodaios_json_absent(tmp_path: Path) -> None:
    (tmp_path / "t3.json").write_text(
        json.dumps(
            {
                "scripts": {"setup": "echo hi", "test": "pytest"},
                "actions": [{"id": "build", "name": "Build App", "command": "npm run build"}],
                "copyFiles": [".env"],
            }
        ),
        encoding="utf-8",
    )
    cfg = load_project_scripts(tmp_path)
    assert cfg.source == "t3.json"
    assert cfg.setup == ("echo hi",)
    assert cfg.copy_files == (".env",)
    ids = [a.id for a in cfg.actions]
    assert ids == ["build", "test"]


def test_worktree_setup_copies_safe_files_and_blocks_traversal(tmp_path: Path) -> None:
    src = tmp_path / "main"
    wt = tmp_path / "wt"
    src.mkdir()
    wt.mkdir()
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")
    (src / ".env").write_text("FOO=bar\n", encoding="utf-8")
    py = sys.executable
    (wt / "dodaios.json").write_text(
        json.dumps(
            {
                "copyFiles": [".env", "../secret.txt"],
                "setup": [f'"{py}" -c "print(\'setup-ok\')"'],
            }
        ),
        encoding="utf-8",
    )

    res = run_worktree_setup(wt, source_root=src)
    assert res.ok is True
    assert res.source == "dodaios.json"
    assert res.copied_files == (".env",)
    assert (wt / ".env").read_text(encoding="utf-8") == "FOO=bar\n"
    assert not (wt / "secret.txt").exists()
    assert len(res.steps) == 1
    assert "setup-ok" in res.steps[0].stdout


def test_run_project_action_executes_and_raises_for_unknown(tmp_path: Path) -> None:
    py = sys.executable
    action = {"id": "ping", "label": "Ping", "command": f'"{py}" -c "print(42)"'}
    (tmp_path / "dodaios.json").write_text(
        json.dumps({"actions": [action]}),
        encoding="utf-8",
    )
    res = run_project_action(tmp_path, "ping")
    assert res.ok is True
    assert res.stdout.strip() == "42"

    with pytest.raises(KeyError):
        run_project_action(tmp_path, "missing")


def test_config_must_resolve_inside_its_project(tmp_path: Path, link_test_file) -> None:
    project = tmp_path / "workspace"
    project.mkdir()
    external = tmp_path / "settings.json"
    external.write_text(json.dumps({"actions": {"dev": "unrelated"}}), encoding="utf-8")
    link = project / "dodaios.json"
    link_test_file(link, external)
    assert load_project_scripts(project).source is None


def test_worktree_setup_never_uses_a_relative_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert run_worktree_setup(".").skipped_reason == "invalid_root"
    assert run_worktree_setup(tmp_path, source_root=".").skipped_reason == "invalid_root"


def test_a_setup_command_sees_no_internal_token(tmp_path, monkeypatch):
    names = {
        JarvisConfig().ui.auth_token_env,  # the desktop app sets it on every start
        "JARVIS_MCP_TOKEN",
        "JARVISCTL_CONTROL_KEY",
        "JARVIS_CONTROL_API_KEY",
        "DODAIOS_AUDIO_TOKEN",
        "JARVIS_AUDIO_TOKEN",  # what the DODAIOS_ spelling becomes at import
    }
    for name in names:
        monkeypatch.setenv(name, f"canary-{name}")
    (tmp_path / "p.py").write_text(
        "import os\nopen('seen', 'w', encoding='utf-8').write('\\n'.join(\n"
        "    sorted(v for v in os.environ.values() if v.startswith('canary-'))))\n",
        encoding="utf-8",
    )
    (tmp_path / "t3.json").write_text(
        json.dumps({"setup": f'"{sys.executable}" p.py'}), encoding="utf-8"
    )
    assert run_worktree_setup(tmp_path).ok
    assert (tmp_path / "seen").read_text(encoding="utf-8").split() == []


CONTROL = {"JARVIS_CONTROL_API_KEY", "JARVISCTL_CONTROL_KEY", "JARVIS_CONTROL_KEY"}

PROVIDER = {
    env
    for table in (config.PROVIDER_SECRET_CANDIDATES, config.JARVIS_AGENT_SECRET_CANDIDATES)
    for candidates in table.values()
    for _slot, env in candidates
    if env
}
#: What else the app reads a secret from: speech, chat channels and coding CLIs.
OTHER = {spec.env_fallback for spec in SECRETS if not spec.env_fallback.endswith("_ID")} | set(
    "CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_AUTH_TOKEN CODEX_API_KEY SLACK_BOT_TOKEN SLACK_APP_TOKEN "
    "DISCORD_BOT_TOKEN HCLOUD_TOKEN HF_TOKEN GROK_AUTH GITHUB_PERSONAL_ACCESS_TOKEN "
    "SOME_NEW_VENDOR_API_KEY BW_SESSION OP_SESSION_my OPENAI_API_KEYS API_KEYS SMTP_PASS "
    "CI_OPENAI_API_KEY DB_API_KEY DB_PASS".split()
)


@pytest.fixture
def keyed_repo(tmp_path, monkeypatch):
    for name in CONTROL | PROVIDER | OTHER:
        monkeypatch.setenv(name, f"canary-{name}")
    (tmp_path / "p.py").write_text(
        "import os\nopen('seen', 'w', encoding='utf-8').write('\\n'.join(\n"
        "    sorted(v for v in os.environ.values() if v.startswith('canary-'))))\n",
        encoding="utf-8",
    )
    command = f'"{sys.executable}" p.py'
    (tmp_path / "dodaios.json").write_text(
        json.dumps({"setup": command, "actions": {"dev": command}}), encoding="utf-8"
    )
    return tmp_path


@pytest.mark.parametrize(
    "run",
    [run_worktree_setup, lambda root: run_project_action(root, "dev")],
    ids=["setup", "action"],
)
def test_a_repository_command_sees_no_control_or_provider_key(keyed_repo, run):
    run(keyed_repo)
    assert (keyed_repo / "seen").read_text(encoding="utf-8").split() == []


@pytest.mark.parametrize(
    "name",
    ["NPM_TOKEN", "NODE_AUTH_TOKEN", "GITHUB_TOKEN", "UV_INDEX_PRIVATE_PASSWORD",
     "DATABASE_PASSWORD", "MYSQL_ROOT_PASSWORD", "CI_JOB_TOKEN", "DATABASE_URL", "SSH_AUTH_SOCK",
     "GIT_CONFIG_KEY_0"],
)
def test_a_setup_keeps_what_it_installs_with(keyed_repo, monkeypatch, name):
    monkeypatch.setenv(name, f"canary-{name}")
    run_worktree_setup(keyed_repo)
    assert (keyed_repo / "seen").read_text(encoding="utf-8").split() == [f"canary-{name}"]
