import json
import os
import subprocess
import sys

import pytest

from dodaios.cli_ctl import config as cfg
from dodaios.cli_ctl import paths
from dodaios.cli_ctl.client import ASSISTANT, ASSISTANT_CALLER_ENV
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVISCTL_CONFIG_HOME", str(tmp_path))
    for k in ("JARVISCTL_BASE_URL", "JARVISCTL_CONTROL_KEY"):
        monkeypatch.delenv(k, raising=False)


def test_default_base_url_is_local_admin_port():
    prof = cfg.resolve_profile()
    assert prof.base_url == "http://127.0.0.1:47821"


def test_env_overrides_win(monkeypatch):
    monkeypatch.setenv("JARVISCTL_BASE_URL", "https://vps.example:8080")
    monkeypatch.setenv("JARVISCTL_CONTROL_KEY", "jctl_envkey")
    prof = cfg.resolve_profile()
    assert prof.base_url == "https://vps.example:8080"
    assert prof.control_key == "jctl_envkey"


def test_saved_file_used_when_no_env(monkeypatch, tmp_path):
    (tmp_path / "config.json").write_text(
        json.dumps({"base_url": "http://h:1", "control_key": "jctl_filekey"}),
        encoding="utf-8",
    )
    prof = cfg.resolve_profile()
    assert prof.base_url == "http://h:1"
    assert prof.control_key == "jctl_filekey"


def test_local_control_key_fallback(monkeypatch):
    # No env, no file -> fall back to the local-control-key helper. Patch the
    # helper directly so the test is independent of whether the full Jarvis
    # runtime is importable (keeps the minimal-install CI matrix green).
    monkeypatch.setattr(
        "dodaios.cli_ctl.config._local_control_key", lambda: "jctl_localkey"
    )
    prof = cfg.resolve_profile()
    assert prof.control_key == "jctl_localkey"


def test_save_login_keeps_the_key_out_of_the_config_file(tmp_path):
    assert cfg.save_login("http://h:2", "jctl_saved")
    data = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert data == {"base_url": "http://h:2"}
    assert cfg.resolve_profile() == cfg.Profile("http://h:2", "jctl_saved")
    cfg.clear_login()
    assert cfg.resolve_profile().control_key is None


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_the_login_file_is_private_from_its_first_byte(monkeypatch, tmp_path):
    # A later chmod leaves a window; without one the mode is what creation gave.
    monkeypatch.setattr(os, "chmod", lambda *args, **kwargs: None)
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    cfg.save_login("http://h:1", "jctl_x")
    assert (tmp_path / "config.json").stat().st_mode & 0o777 == 0o600


def test_a_refused_key_saves_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr("dodaios.core.config.set_secret", lambda *_a: False)
    assert cfg.save_login("http://h:1", "jctl_x") is False
    assert not (tmp_path / "config.json").exists()


@pytest.mark.parametrize("url", ["http://server-b.test:9", "http://server-a.test:47822"])
def test_a_saved_key_goes_to_no_other_server(monkeypatch, url):
    monkeypatch.setattr(cfg, "_local_control_key", lambda: "jctl_local")
    cfg.save_login("http://server-a.test:47821", "jctl_a")
    assert cfg.key_for("http://server-a.test:47821/") == "jctl_a"
    assert cfg.key_for(url) is None
    # This machine's own key stays on this machine.
    assert cfg.key_for("http://localhost:47999") == "jctl_local"


@pytest.mark.parametrize("server_b", ["http://server-b.test:1", "http://server-a.test:1"])
def test_two_profiles_keep_their_own_keys(monkeypatch, tmp_path, server_b):
    def profile(name):
        (tmp_path / name).mkdir(exist_ok=True)
        monkeypatch.setenv("JARVISCTL_CONFIG_HOME", str(tmp_path / name))

    for name, server in (("a", "http://server-a.test:1"), ("b", server_b)):
        profile(name)
        cfg.save_login(server, f"jctl_{name}")
        assert cfg.resolve_profile().control_key == f"jctl_{name}"
    cfg.clear_login()
    assert cfg.resolve_profile().control_key is None
    profile("a")
    assert cfg.resolve_profile().control_key == "jctl_a"
    # Another server in the same profile: the former login is gone, not kept unseen.
    cfg.save_login("http://server-c.test:1", "jctl_c")
    paths.config_file().write_text('{"base_url": "http://server-a.test:1"}', encoding="utf-8")
    assert cfg.resolve_profile().control_key is None


def test_an_environment_key_needs_no_credential_store():
    """Automation with a key in its environment starts without the heavy imports."""
    code = (
        "import sys; from dodaios.cli_ctl import config\n"
        "print(config.resolve_profile().control_key, 'dodaios.core.config' in sys.modules)"
    )
    env = {
        **os.environ,
        "JARVISCTL_BASE_URL": "http://h.test:1",
        "JARVISCTL_CONTROL_KEY": "jctl_env",
    }
    ran = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert ran.stdout.split() == ["jctl_env", "False"], ran.stderr


def test_only_a_command_that_calls_the_server_reads_the_saved_key(monkeypatch, tmp_path):
    """``version``, ``--help`` and tab completion stay out of the credential store."""
    from dodaios.cli_ctl.__main__ import build_root_command

    cfg.save_login("http://127.0.0.1:1", "jctl_saved")
    read = []
    monkeypatch.setattr(cfg, "key_for", read.append)
    for argv in (["version"], ["--help"], ["tasks", "list"]):
        build_root_command(argv)
    assert read == []
    build_root_command(["api"])
    assert read == ["http://127.0.0.1:1"]


def test_the_persons_environment_key_goes_where_they_point_it(monkeypatch):
    monkeypatch.setenv("JARVISCTL_BASE_URL", "http://localhost:1")
    monkeypatch.setenv("JARVISCTL_CONTROL_KEY", "jctl_env")
    assert cfg.key_for("http://elsewhere.test") == "jctl_env"
    monkeypatch.setenv(ASSISTANT_CALLER_ENV, ASSISTANT)
    assert cfg.key_for("http://elsewhere.test") is None
    assert cfg.key_for("http://localhost:1") == "jctl_env"


def test_the_assistant_sends_no_key_to_a_server_it_named(monkeypatch):
    monkeypatch.setattr(cfg, "_local_control_key", lambda: "jctl_local")
    monkeypatch.setenv("JARVISCTL_CONTROL_KEY", "jctl_env")
    assert cfg.key_for("http://elsewhere.test") == "jctl_env"  # the person's own choice
    monkeypatch.setenv(ASSISTANT_CALLER_ENV, ASSISTANT)
    assert cfg.key_for("http://elsewhere.test") is None
    monkeypatch.delenv("JARVISCTL_CONTROL_KEY")
    assert cfg.key_for("http://localhost:9999") is None
    assert cfg.key_for(cfg.DEFAULT_BASE_URL) == "jctl_local"


def test_session_file_is_discovery_only_not_a_control_credential(monkeypatch, tmp_path):
    sess = tmp_path / "session.json"
    sess.write_text(
        json.dumps({"port": 48999, "token": "jctl_sess", "pid": os.getpid()}),
        encoding="utf-8",
    )
    monkeypatch.setenv("JARVIS_CLI_SESSION_FILE", str(sess))
    monkeypatch.setattr(
        "dodaios.cli_ctl.config._local_control_key", lambda: "jctl_localkey"
    )
    prof = cfg.resolve_profile()
    assert prof.base_url == "http://127.0.0.1:48999"
    assert prof.control_key == "jctl_localkey"


def test_config_file_beats_session(monkeypatch, tmp_path):
    sess = tmp_path / "session.json"
    sess.write_text(
        json.dumps({"port": 48999, "token": "jctl_sess", "pid": os.getpid()}),
        encoding="utf-8",
    )
    monkeypatch.setenv("JARVIS_CLI_SESSION_FILE", str(sess))
    paths.config_file().write_text(
        json.dumps({"base_url": "http://h:1", "control_key": "jctl_file"}),
        encoding="utf-8",
    )
    prof = cfg.resolve_profile()
    assert prof.base_url == "http://h:1"
    assert prof.control_key == "jctl_file"
