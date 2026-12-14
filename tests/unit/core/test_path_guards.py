"""Unit tests for dodaios.core.path_guards and its IDE / marketplace integrations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dodaios.core.path_guards import (
    PathGuardError,
    is_git_internal_path,
    is_sensitive_filename,
    validate_plugin_args,
    validate_plugin_option_value,
    validate_plugin_options,
    validate_repo_relative_path,
)
from dodaios.marketplace.agent_plugins_loader import (
    EXTENSION_NAMESPACE,
    AgentPluginError,
    convert_manifest,
)


@pytest.mark.parametrize(
    "valid,expected",
    [
        ("src/app.py", "src/app.py"),
        ("./src/app.py", "src/app.py"),
        ("src\\nested\\file.ts", "src/nested/file.ts"),
        (".gitignore", ".gitignore"),
        (".gitattributes", ".gitattributes"),
        (".env.example", ".env.example"),
        ("config/.env.sample", "config/.env.sample"),
        ("src/auth.ts", "src/auth.ts"),
    ],
)
def test_validate_repo_relative_path_accepts_safe_paths(valid: str, expected: str) -> None:
    assert validate_repo_relative_path(valid) == expected


@pytest.mark.parametrize(
    "bad,expected_code",
    [
        ("", "invalid_path"),
        ("   ", "invalid_path"),
        (".", "invalid_path"),
        ("./", "invalid_path"),
        ("-rf", "invalid_path"),
        ("--exec=sh", "invalid_path"),
        ("src/a\x00b.py", "invalid_path"),
        ("../outside.py", "traversal"),
        ("src/../../outside.py", "traversal"),
        ("src\\..\\outside.py", "traversal"),
        ("/etc/passwd", "traversal"),
        ("C:/Windows/win.ini", "traversal"),
        ("~/secret.txt", "traversal"),
        (".git", "git_internal"),
        (".git/config", "git_internal"),
        (".GIT/hooks/pre-commit", "git_internal"),
        ("sub/.git/HEAD", "git_internal"),
        (".env", "sensitive_file"),
        ("./.env", "sensitive_file"),
        ("deploy/.env.production", "sensitive_file"),
        ("certs/server.pem", "sensitive_file"),
        ("tls/private.KEY", "sensitive_file"),
        ("secrets/bundle.p12", "sensitive_file"),
        ("credentials.json", "sensitive_file"),
        ("config/auth.json", "sensitive_file"),
        (".netrc", "sensitive_file"),
    ],
)
def test_validate_repo_relative_path_rejects_unsafe_paths(bad: str, expected_code: str) -> None:
    with pytest.raises(PathGuardError) as exc:
        validate_repo_relative_path(bad)
    assert exc.value.code == expected_code


def test_allow_sensitive_still_blocks_traversal_and_git_internal() -> None:
    assert validate_repo_relative_path(".env", allow_sensitive=True) == ".env"
    with pytest.raises(PathGuardError) as exc_git:
        validate_repo_relative_path(".git/config", allow_sensitive=True)
    assert exc_git.value.code == "git_internal"
    with pytest.raises(PathGuardError) as exc_trav:
        validate_repo_relative_path("../.env", allow_sensitive=True)
    assert exc_trav.value.code == "traversal"


def test_predicates_detect_git_and_sensitive_files() -> None:
    assert is_git_internal_path(".git/index")
    assert not is_git_internal_path(".gitignore")
    assert is_sensitive_filename("a/b/credentials.json")
    assert is_sensitive_filename("id_rsa")
    assert not is_sensitive_filename(".env.template")


def test_validate_plugin_options_accepts_safe_values() -> None:
    options = {
        "api_base": "https://api.example.com/v1",
        "token": "$plugin_demo_access_token",
        "timeout_ms": 5000,
        "enabled": True,
        "nested": {"tags": ["alpha", "beta"], "template": ".env.example"},
    }
    assert validate_plugin_options(options) == options


@pytest.mark.parametrize(
    "bad_options,expected_code",
    [
        ({"PATH": "/opt/custom/bin"}, "invalid_option"),
        ({"LD_PRELOAD": "/opt/custom/lib.so"}, "invalid_option"),
        ({"NODE_OPTIONS": "--require=/opt/custom/x.js"}, "invalid_option"),
        ({"bad key": "value"}, "invalid_option"),
        ({"../escape": "value"}, "invalid_option"),
        ({"config_path": "../secrets.yaml"}, "traversal"),
        ({"git_dir": ".git/hooks/post-checkout"}, "git_internal"),
        ({"env_file": ".env"}, "sensitive_file"),
        ({"cert": "keys/client.pem"}, "sensitive_file"),
        ({"key": "tls/server.key"}, "sensitive_file"),
        ({"creds": "config/credentials.json"}, "sensitive_file"),
        ({"auth": "auth.json"}, "sensitive_file"),
        ({"uri": "file:///etc/passwd"}, "invalid_option"),
        ({"nested": {"items": ["ok", "../../etc/shadow"]}}, "traversal"),
    ],
)
def test_validate_plugin_options_rejects_unsafe_inputs(
    bad_options: dict[str, Any], expected_code: str
) -> None:
    with pytest.raises(PathGuardError) as exc:
        validate_plugin_options(bad_options)
    assert exc.value.code == expected_code


def test_validate_plugin_args_checks_flags_and_values() -> None:
    assert validate_plugin_args(["-y", "@scope/pkg@1.2.3", "--port=8080"]) == [
        "-y",
        "@scope/pkg@1.2.3",
        "--port=8080",
    ]
    for bad in [
        ["--env-file=.env"],
        ["--key=private.key"],
        ["--config=../../etc/passwd"],
        [".git/config"],
        ["credentials.json"],
    ]:
        with pytest.raises(PathGuardError):
            validate_plugin_args(bad)


def test_validate_plugin_option_value_rejects_unsupported_type() -> None:
    with pytest.raises(PathGuardError) as exc:
        validate_plugin_option_value("obj", object())
    assert exc.value.code == "invalid_option"


def test_marketplace_manifest_rejects_protected_options_and_args() -> None:
    base_plugin: dict[str, Any] = {
        "name": "safe-demo",
        "description": "Demo plugin",
        "extensions": {
            EXTENSION_NAMESPACE: {
                "auth": {
                    "mode": "pat_paste",
                    "token_creation_url": "https://demo.example/tokens",
                    "instruction_md": "Paste a token.",
                },
                "options": {"secret_file": ".env"},
            }
        },
    }
    with pytest.raises(AgentPluginError, match="options"):
        convert_manifest(base_plugin)

    base_plugin["extensions"][EXTENSION_NAMESPACE]["options"] = {"region": "us-east-1"}
    bad_mcp = {
        "mcpServers": {
            "safe-demo": {
                "type": "stdio",
                "command": "npx",
                "args": ["-y", "@demo/server@1.0.0", "--creds=credentials.json"],
            }
        }
    }
    with pytest.raises(AgentPluginError, match="credentials.json|protected credential"):
        convert_manifest(base_plugin, bad_mcp)


def test_branch_file_diff_rejects_sensitive_and_git_paths(tmp_path: Path) -> None:
    from dodaios.agentic_ide import branch_contents

    for bad in [".env", "certs/server.pem", "auth.json", ".git/config", "../escape.py"]:
        with pytest.raises(PathGuardError):
            branch_contents.branch_file_diff(tmp_path, "feature", "main", bad)
