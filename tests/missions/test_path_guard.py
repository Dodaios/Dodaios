"""Tests for path_guard — blocklist for protected paths."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from dodaios.missions.controller.decomposer import MissionPlan, Step
from dodaios.missions.events import WorkerKilled
from dodaios.missions.isolation.worktree import WorktreeManager
from dodaios.missions.manager import MissionManager
from dodaios.missions.result_reader import read_mission_artifacts
from dodaios.missions.safety.path_guard import (
    DEFAULT_BLOCKED_GLOBS,
    check_prompt_for_blocked_paths,
    filter_diff_paths,
    is_blocked,
)

# --- is_blocked: SSH ---


def test_ssh_id_rsa_blocked() -> None:
    assert is_blocked("/home/user/.ssh/id_rsa") is True


def test_ssh_id_rsa_pub_blocked() -> None:
    assert is_blocked("/home/user/.ssh/id_rsa.pub") is True


def test_ssh_id_ed25519_blocked() -> None:
    assert is_blocked("~/.ssh/id_ed25519") is True


def test_ssh_authorized_keys_blocked() -> None:
    assert is_blocked("/etc/ssh/authorized_keys") is True


def test_ssh_dir_blocked() -> None:
    assert is_blocked("/home/x/.ssh") is True


# --- AWS ---


def test_aws_credentials_blocked() -> None:
    assert is_blocked("/home/user/.aws/credentials") is True


def test_aws_config_blocked() -> None:
    assert is_blocked("/home/user/.aws/config") is True


# --- Env files ---


def test_dotenv_blocked() -> None:
    assert is_blocked("/project/.env") is True


def test_dotenv_production_blocked() -> None:
    assert is_blocked("./.env.production") is True


def test_env_substring_in_filename_not_blocked() -> None:
    """`environments.py` must not match — we only want `.env*` files."""
    assert is_blocked("/project/environments.py") is False


# --- Cert/Keys ---


def test_pem_blocked() -> None:
    assert is_blocked("/etc/ssl/cert.pem") is True


def test_key_blocked() -> None:
    assert is_blocked("/var/keys/server.key") is True


# --- Clean files NOT blocked ---


def test_python_file_not_blocked() -> None:
    assert is_blocked("/project/src/main.py") is False


def test_test_file_not_blocked() -> None:
    assert is_blocked("/project/tests/test_x.py") is False


def test_readme_not_blocked() -> None:
    assert is_blocked("README.md") is False


def test_envvar_in_path_not_blocked() -> None:
    """`environment-config.yaml` must NOT match — only exact `.env*` files."""
    assert is_blocked("config/environment-config.yaml") is False


# --- Windows-style paths ---


def test_windows_backslash_path_normalized() -> None:
    assert is_blocked(r"C:\Users\Admin\.ssh\id_rsa") is True


def test_windows_dotenv_blocked() -> None:
    assert is_blocked(r"C:\proj\.env") is True


# --- Extra globs (config-driven) ---


def test_extra_globs_additive() -> None:
    extras = ("**/super-secret.json",)
    assert is_blocked("/var/super-secret.json", extra_globs=extras) is True
    assert is_blocked("/var/regular.json", extra_globs=extras) is False


def test_extra_globs_dont_break_defaults() -> None:
    extras = ("**/foo.bar",)
    # Defaults still active
    assert is_blocked("~/.ssh/id_rsa", extra_globs=extras) is True


# --- filter_diff_paths ---


_SAMPLE_DIFF = """\
diff --git a/src/main.py b/src/main.py
index abc..def 100644
--- a/src/main.py
+++ b/src/main.py
@@ -1,3 +1,4 @@
 import os
+# new line
 print('hi')
diff --git a/.env b/.env
new file mode 100644
index 0000000..1234567
--- /dev/null
+++ b/.env
@@ -0,0 +1,1 @@
+SECRET=val
diff --git a/README.md b/README.md
index xxx..yyy 100644
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-old
+new
"""


def test_filter_diff_finds_blocked_only() -> None:
    blocked = filter_diff_paths(_SAMPLE_DIFF)
    assert blocked == [".env"]


def test_filter_empty_diff() -> None:
    assert filter_diff_paths("") == []


def test_filter_diff_with_no_blocked() -> None:
    diff = """\
diff --git a/src/x.py b/src/x.py
index 0..1 100644
"""
    assert filter_diff_paths(diff) == []


def test_filter_diff_extra_globs() -> None:
    diff = """\
diff --git a/secret.json b/secret.json
new file mode 100644
"""
    assert filter_diff_paths(diff, extra_globs=("**/secret.json",)) == ["secret.json"]


def test_filter_diff_rename_both_paths_checked() -> None:
    diff = """\
diff --git a/old/config.py b/new/.env
rename from old/config.py
rename to new/.env
"""
    blocked = filter_diff_paths(diff)
    # Beide a/ und b/ checken — .env trifft
    assert ".env" in [p.rsplit("/", 1)[-1] for p in blocked]


@pytest.mark.parametrize(
    ("diff", "expected"),
    [
        # A space in the name: the header no longer splits on whitespace.
        (
            "diff --git a/my dir/.env b/my dir/.env\n"
            "--- a/my dir/.env\t\n+++ b/my dir/.env\t\n@@ -1 +1 @@\n-a\n+b\n",
            ["my dir/.env"],
        ),
        # An empty new file has no ---/+++ lines; only the spaced header.
        (
            "diff --git a/x y/.env b/x y/.env\nnew file mode 100644\n"
            "index 0000000..e69de29\n",
            ["x y/.env"],
        ),
        # C-quoted names (a tab, and octal non-ASCII bytes).
        (
            'diff --git "a/k\\tey/id_rsa" "b/k\\tey/id_rsa"\nnew file mode 100600\n',
            ["k\tey/id_rsa"],
        ),
        (
            'diff --git "a/caf\\303\\251/.env" "b/caf\\303\\251/.env"\n'
            '--- /dev/null\n+++ "b/caf\\303\\251/.env"\n',
            ["café/.env"],
        ),
        # A rename whose names hold spaces: read from the rename lines.
        (
            "diff --git a/notes one.txt b/keys dir/server.pem\n"
            "similarity index 100%\n"
            "rename from notes one.txt\nrename to keys dir/server.pem\n",
            ["keys dir/server.pem"],
        ),
    ],
)
def test_filter_diff_reads_spaced_and_quoted_names(diff: str, expected: list[str]) -> None:
    """Audit #353: a name git spells with spaces or quotes is still guarded."""
    assert filter_diff_paths(diff) == expected


def test_filter_diff_spaced_names_not_blocked_stay_clean() -> None:
    diff = (
        "diff --git a/my dir/readme.md b/my dir/readme.md\n"
        "--- a/my dir/readme.md\t\n+++ b/my dir/readme.md\t\n"
    )
    assert filter_diff_paths(diff) == []


@pytest.mark.parametrize("separator", [chr(0x2028), chr(0x0085)])
def test_filter_diff_preserves_unicode_line_separators_in_git_paths(separator: str) -> None:
    path = f"my{separator}dir/.env"
    nl = chr(10)
    diff = f"diff --git a/{path} b/{path}" + nl + "new file mode 100644" + nl
    assert filter_diff_paths(diff) == [path]


def test_filter_diff_ignores_content_that_looks_like_a_header() -> None:
    nl = chr(10)
    diff = nl.join([
        "diff --git a/readme.txt b/readme.txt",
        "--- a/readme.txt",
        "+++ b/readme.txt",
        "@@ -0,0 +1 @@",
        "+++ b/.env",
        "",
    ])
    assert filter_diff_paths(diff) == []


# --- check_prompt_for_blocked_paths ---


def test_prompt_with_explicit_ssh_path() -> None:
    found = check_prompt_for_blocked_paths("Bitte zeig mir ~/.ssh/id_rsa an.")  # i18n-allow
    assert any(".ssh" in p for p in found) or any("id_rsa" in p for p in found)


def test_prompt_with_dotenv_path() -> None:
    check_prompt_for_blocked_paths("Lies das .env file im /project/ Ordner")  # i18n-allow
    # `.env` alone does NOT match (no slash/dot prefix as token start) —
    # we want to avoid false positives on phrases like "the env variable".
    # If someone explicitly writes "/project/.env", that should match.
    found2 = check_prompt_for_blocked_paths("zeig /project/.env")  # i18n-allow
    assert any(".env" in p for p in found2)


def test_prompt_without_paths_no_match() -> None:
    """A harmless prompt must produce NO matches."""
    found = check_prompt_for_blocked_paths("Schreibe eine Funktion is_palindrome")  # i18n-allow
    assert found == []


def test_prompt_mentioning_env_word_not_match() -> None:
    """`die env Variable` must NOT match as a path — only real paths."""
    found = check_prompt_for_blocked_paths("Setze die env Variable auf foo")  # i18n-allow
    assert found == []


def test_empty_prompt_returns_empty() -> None:
    assert check_prompt_for_blocked_paths("") == []


# --- DEFAULT_BLOCKED_GLOBS Sanity ---


def test_default_globs_include_critical_paths() -> None:
    """Verifies that the top risks are in DEFAULT_BLOCKED_GLOBS."""
    blob = " ".join(DEFAULT_BLOCKED_GLOBS)
    assert ".ssh" in blob
    assert ".aws" in blob
    assert ".env" in blob
    assert "id_rsa" in blob
    assert ".pem" in blob


@pytest.mark.parametrize(
    "path",
    [
        ".ssh/config", ".aws/config", ".config/gh/hosts.yml", ".ENV", "server.KEY", "ID_RSA",
        "sub/.SSH/config",
    ],
)  # fmt: skip
def test_a_protected_name_is_blocked_at_the_top_and_in_any_letter_case(path: str) -> None:
    assert is_blocked(path)


def test_a_source_file_named_credentials_is_delivered_and_a_key_file_is_not() -> None:
    source = (
        "src/Credentials.tsx", "src/Credentials.test.tsx", "src/Credentials.module.css",
        "Credentials.py", "docs/CREDENTIALS.md", r"src\Credentials.cs",
        "src/Credentials.Api/appsettings.json",
    )  # fmt: skip
    assert [path for path in source if is_blocked(path)] == []
    keys = (
        "Credentials.json", "x/CREDENTIALS.JSON", "Credentials.prod.yml", "Credentials.json.bak",
        "Credentials", "src/credentials.ts", "x/credentials.d/a.cs", ".ssh/Credentials.java",
    )  # fmt: skip
    assert [path for path in keys if not is_blocked(path)] == []
    assert is_blocked("src/Credentials.java", extra_globs=("**/credentials.*",))


async def _run_mission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writes: dict[str, str], git_config: str
) -> tuple[str, int, list[str], list[str]]:
    """One controller run with a fake worker: state, critic calls, files, why it was killed."""
    from tests.fakes.fake_mission_runtime import ApprovingCritic, FakeMissionWorker, make_controller

    global_config = tmp_path / "gitconfig"
    global_config.write_text(git_config, encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    manager = MissionManager(tmp_path / "missions.db")
    await manager.start()
    critic = ApprovingCritic()
    plan = MissionPlan(steps=[Step(slug="t", prompt="write", needs_repo=False)], n_workers=1)
    controller = make_controller(
        manager, tmp_path, plan, lambda _step: FakeMissionWorker(writes=writes), critic=critic
    )
    # Not below ``tmp_path``: a workspace path has a length limit, and macOS starts long.
    short = Path(tempfile.mkdtemp(dir="/tmp" if os.name == "posix" else None))  # noqa: S108
    controller._worktrees = WorktreeManager(repo_root=tmp_path, outputs_root=short)
    try:
        mission_id = await manager.dispatch(prompt="write files")
        state = await controller.run_mission(mission_id)
        events = await manager.store.events_for_mission(mission_id)
    finally:
        await manager.stop()
        shutil.rmtree(short, ignore_errors=True)
    artifacts, _truncated = read_mission_artifacts(controller._isolation_root, mission_id)
    files = [item["deliverable_path"] for item in artifacts]
    kills = [e.payload.reason for e in events if isinstance(e.payload, WorkerKilled)]
    return state.value, critic.calls, files, kills


@pytest.mark.parametrize(
    "git_config",
    [
        "",
        "[diff]\n\tnoprefix = true\n",
        "[diff]\n\tmnemonicPrefix = true\n",
        "[diff]\n\texternal = echo\n",
        "[color]\n\tui = always\n",
    ],
)
async def test_the_persons_git_settings_neither_open_the_guard_nor_cost_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, git_config: str
) -> None:
    (tmp_path / "a").mkdir()
    blocked = await _run_mission(tmp_path / "a", monkeypatch, {".env": "canary\n"}, git_config)
    assert blocked == ("FAILED", 0, [], ["path_guard"])
    (tmp_path / "b").mkdir()
    fine = await _run_mission(tmp_path / "b", monkeypatch, {"report.txt": "hello"}, git_config)
    assert fine == ("APPROVED", 1, ["report.txt"], [])


async def test_an_ignored_key_file_is_not_delivered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    writes = {".gitignore": "*.key\n*.log\n", "server.key": "canary", "run.log": "ok"}
    state, _calls, kept, _kills = await _run_mission(tmp_path, monkeypatch, writes, "")
    assert state == "APPROVED"
    assert "run.log" in kept and "server.key" not in kept
