""" "Automatic" placement over this PC and the computers, and GitHub sharing."""

from __future__ import annotations

import os
import random
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.computers import github_access, identity, placement, remote_os, service
from dodaios.computers.models import Computer, ComputerHealth
from dodaios.computers.service import ComputerError, ComputerService
from dodaios.computers.store import ComputerStore
from dodaios.ui.web import computers_routes
from dodaios.ui.web.surface_security import caller_gate
from tests.fakes.fake_ssh_server import FakeSshServer

# -- placement ---------------------------------------------------------------------


def _machine(
    cid: str, *, weight: int = 2, status: str = "online", enabled: bool = True
) -> Computer:
    return Computer(
        id=cid,
        name=cid,
        host="203.0.113.1",
        created_at=1.0,
        placement_weight=weight,
        enabled=enabled,
        health=ComputerHealth(status=status),  # type: ignore[arg-type]
    )


def test_only_switched_on_online_computers_with_a_share_are_candidates() -> None:
    computers = [
        _machine("c_ok"),
        _machine("c_more", weight=3),
        _machine("c_never", weight=0),
        _machine("c_off", enabled=False),
        _machine("c_down", status="offline"),
    ]

    pool = placement.candidates(
        placement.PlacementSettings(enabled=True, local_weight=1), computers
    )

    assert pool == [(None, 1), ("c_ok", 2), ("c_more", 4)]


def test_pick_follows_the_shares() -> None:
    computers = [_machine("c_a", weight=3), _machine("c_b", weight=1)]
    settings = placement.PlacementSettings(enabled=True, local_weight=0)
    rng = random.Random(7)  # noqa: S311 — a seeded test, not a secret

    picks = [placement.pick(settings, computers, rng=rng) for _ in range(2000)]

    share_a = picks.count("c_a") / len(picks)
    assert 0.75 < share_a < 0.85  # 4 : 1
    assert None not in picks


def test_with_nothing_else_this_pc_takes_the_work() -> None:
    settings = placement.PlacementSettings(enabled=True, local_weight=0)

    assert placement.pick(settings, [_machine("c_x", status="offline")]) is None
    assert placement.pick(settings, []) is None


def test_settings_round_trip_and_survive_garbage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "computers" / "placement.json"
    monkeypatch.setattr(placement, "_path", lambda: path)

    assert placement.load() == placement.PlacementSettings()
    placement.save(placement.PlacementSettings(enabled=True, local_weight=3))
    assert placement.load() == placement.PlacementSettings(enabled=True, local_weight=3)
    path.write_text('{"enabled": true, "local_weight": 9}', encoding="utf-8")
    assert placement.load() == placement.PlacementSettings(enabled=True, local_weight=2)
    path.write_text("not json", encoding="utf-8")
    assert placement.load() == placement.PlacementSettings()


def test_a_share_outside_the_scale_is_refused(computer_service: ComputerService) -> None:
    computer_service._store.add(_machine("c_w"))  # noqa: SLF001

    with pytest.raises(ComputerError):
        computer_service.update("c_w", placement_weight=5)
    assert computer_service.update("c_w", placement_weight=0).placement_weight == 0


@pytest.fixture
def client(
    computer_service: ComputerService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    monkeypatch.setattr(computers_routes, "get_service", lambda: computer_service)
    monkeypatch.setattr(placement, "_path", lambda: tmp_path / "placement.json")
    app = FastAPI()
    app.include_router(computers_routes.router)
    return TestClient(app)


def test_placement_routes(client: TestClient, computer_service: ComputerService) -> None:
    assert client.get("/api/computers/placement").json() == {"enabled": False, "local_weight": 2}
    assert client.put("/api/computers/placement", json={"enabled": True}).json() == {
        "enabled": True,
        "local_weight": 2,
    }
    assert client.put("/api/computers/placement", json={"local_weight": 0}).json() == {
        "enabled": True,
        "local_weight": 0,
    }
    assert client.put("/api/computers/placement", json={"local_weight": 7}).status_code == 422
    computer_service._store.add(_machine("c_only"))  # noqa: SLF001

    assert client.post("/api/computers/placement/pick").json() == {"computer_id": "c_only"}
    assert (
        client.patch("/api/computers/c_only", json={"placement_weight": 0}).json()[
            "placement_weight"
        ]
        == 0
    )
    assert client.post("/api/computers/placement/pick").json() == {"computer_id": None}


# -- GitHub sharing -----------------------------------------------------------------


@pytest.fixture
def computers(tmp_path: Path, secret_box, monkeypatch: pytest.MonkeyPatch) -> ComputerService:  # noqa: ANN001
    path = tmp_path / "computers.json"
    monkeypatch.setattr("dodaios.computers.store.default_path", lambda: path)
    svc = ComputerService(ComputerStore(path))
    monkeypatch.setattr(service, "_SERVICE", svc)
    return svc


@pytest.fixture
async def ssh_server(tmp_path: Path):  # noqa: ANN201
    home = tmp_path / "remote-home"
    home.mkdir()
    server = FakeSshServer(sftp_root=home)
    server.state.authorized.add(identity.public_key_line())
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@pytest.fixture
async def box(computers: ComputerService, ssh_server: FakeSshServer):  # noqa: ANN201
    return await computers.add_server(name="Box", host="127.0.0.1", port=ssh_server.port)


TOKEN = "gho_" + "x" * 36  # noqa: S105 — a fixture, not a credential


def _token(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    from dodaios.agentic_ide import github_link

    monkeypatch.setattr(
        github_link,
        "credential",
        lambda: github_link.Credential(token=value, source="gh") if value else None,
    )


async def test_sharing_writes_an_owner_only_env_file_and_the_helper(
    box,  # noqa: ANN001
    ssh_server: FakeSshServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _token(monkeypatch, TOKEN)

    shared = await github_access.share(box.id)

    saved = ssh_server.sftp_root / ".config" / "jarvis" / "github.env"
    text = saved.read_text(encoding="utf-8")
    assert f"export GH_TOKEN={TOKEN}\n" in text and f"export GITHUB_TOKEN={TOKEN}\n" in text
    if sys.platform != "win32":
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600
        # Shared again over a file that others could read and one of them has open.
        saved.write_text("old\n", encoding="utf-8")
        saved.chmod(0o644)
        with saved.open(encoding="utf-8") as other_account:
            await github_access.share(box.id)
            assert other_account.read() == "old\n"
        assert TOKEN in saved.read_text(encoding="utf-8")
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600
        assert [p.name for p in saved.parent.iterdir()] == ["github.env"]
    assert shared.github_shared_at is not None
    # An earlier login leaves tmux while its file still says which one it was.
    scripts = ssh_server.state.commands
    cleared, configured = (
        next(i for i, command in enumerate(scripts) if text in command)
        for text in ("tmux set-environment -gu", github_access.HELPER)
    )
    assert cleared < configured
    # The token travelled only in the file, never on a command line or in a script.
    assert not any(TOKEN in command for command in ssh_server.state.commands)
    assert any(github_access.HELPER in command for command in ssh_server.state.commands)

    removed = await github_access.unshare(box.id)
    assert removed.github_shared_at is None
    assert any(remote_os.GITHUB_ENV_FILE in command for command in ssh_server.state.commands)


async def test_a_login_that_could_not_be_removed_stays_marked_as_shared(
    box,  # noqa: ANN001
    computers: ComputerService,
    ssh_server: FakeSshServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _token(monkeypatch, TOKEN)
    await github_access.share(box.id)

    async def cannot_remove(command, process) -> bool:  # noqa: ANN001
        if "rm -f" not in command:
            return False
        process.stderr.write("rm: cannot remove 'github.env': Permission denied\n")
        process.exit(1)
        return True

    ssh_server.state.handler = cannot_remove
    with pytest.raises(ComputerError) as caught:
        await github_access.unshare(box.id)

    assert caught.value.kind == "unshare_failed"
    kept = computers.get(box.id)
    assert kept is not None and kept.github_shared_at is not None


async def test_sharing_without_a_github_login_says_how_to_connect(
    box,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _token(monkeypatch, None)

    with pytest.raises(ComputerError) as caught:
        await github_access.share(box.id)

    assert caught.value.kind == "github_missing"


def test_every_launcher_sources_the_github_file_after_the_agent_file() -> None:
    lines = remote_os._source_agent_env().splitlines()  # noqa: SLF001

    assert remote_os.AGENT_ENV_FILE in lines[0]
    assert remote_os.GITHUB_ENV_FILE in lines[1]


def _real_bash() -> str | None:
    found = shutil.which("bash")
    if found is None or "system32" in found.lower():  # WSL's launcher, not a POSIX bash
        return None
    return found if shutil.which("git") else None


@pytest.mark.skipif(_real_bash() is None, reason="needs bash and git")
def test_the_helper_hands_git_the_token_and_is_removed_cleanly(tmp_path: Path) -> None:
    bash = _real_bash()
    assert bash is not None
    home = tmp_path / "home"
    (home / ".config" / "jarvis").mkdir(parents=True)
    (home / ".config" / "jarvis" / "github.env").write_text(
        github_access.env_file_body(TOKEN), encoding="utf-8"
    )
    env = {
        **os.environ,
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GH_TOKEN": "",
    }
    env.pop("XDG_CONFIG_HOME", None)
    env.pop("GIT_CONFIG_GLOBAL", None)  # it would beat HOME: the tests write there

    def bash_run(script: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 — a fixed local bash in a temp HOME
            [bash, "-c", script],
            capture_output=True,
            text=True,
            env={**env, **extra},
            check=False,
            timeout=60,
        )

    assert bash_run(github_access.helper_script(True)).returncode == 0
    fill = bash_run(
        '. "$HOME/.config/jarvis/github.env"; '
        "printf 'protocol=https\\nhost=github.com\\n\\n' | git credential fill"
    )
    assert f"password={TOKEN}" in fill.stdout, fill.stderr
    assert "username=x-access-token" in fill.stdout

    assert bash_run(github_access.helper_script(False)).returncode == 0
    left = bash_run("git config --global --get-all credential.https://github.com.helper")
    assert left.stdout.strip() == ""
    assert not (home / ".config" / "jarvis" / "github.env").exists()


@pytest.mark.parametrize(
    ("steps", "kept"),
    [
        (["off"], ["store"]),
        (["on", "on", "off"], ["store"]),  # sharing twice must not lose it either
        (["on", "cache", "off"], ["store", "cache"]),
        (["on", "cache", "on", "off"], ["store", "cache"]),
        (["on", "cache", "on", "off", "on", "off"], ["store", "cache"]),
    ],
    ids=lambda value: "-".join(value),
)
def test_unsharing_keeps_a_helper_the_user_set_themselves(
    tmp_path: Path, steps: list[str], kept: list[str]
) -> None:
    """Also one they added while the login was shared; ours never comes back as theirs."""
    bash = _real_bash()
    if bash is None:
        pytest.skip("needs bash and git")
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"}
    env.pop("XDG_CONFIG_HOME", None)
    env.pop("GIT_CONFIG_GLOBAL", None)  # it would beat HOME: the tests write there
    key = "credential.https://github.com.helper"

    def run(script: str) -> str:
        done = subprocess.run(  # noqa: S603
            [bash, "-c", script], env=env, check=True, timeout=60, capture_output=True, text=True
        )
        return done.stdout

    run(f"git config --global {key} store")
    for step in steps:
        if step in ("on", "off"):
            run(github_access.helper_script(step == "on"))
        else:
            run(f"git config --global --add {key} {step}")

    assert run(f"git config --global --get-all {key}").splitlines() == kept
    assert "replacedhelper" not in run("git config --global --list").lower()


async def test_live_pick_checks_capacity_freshness_and_runner_readiness(monkeypatch):
    import time
    from types import SimpleNamespace

    from dodaios.agentic_ide import remote
    from dodaios.computers.models import ComputerFacts

    def host(name, load, memory, age=0, weight=2):
        return _machine(name, weight=weight).model_copy(update={
            "facts": ComputerFacts(cpu_count=8),
            "health": ComputerHealth(status="online", checked_at=time.time()-age,
                                     mem_used_pct=memory, load_1m=load),
        })

    machines = {c.id: c for c in [
        host("busy", 8, 10), host("full", 0, 98), host("future", 0, 5, -50),
        host("stale", 0, 5, 120), host("manual", 0, 1, weight=0),
        host("good", 1, 25), host("missing", 0, 1), host("less", 4, 50),
    ]}
    checked, tried = [], []

    async def check(cid):
        checked.append(cid)
        return machines[cid]

    async def ready(_pool, commands, name):
        tried.append(name)
        assert commands == {"git": "git", "runner": "agent"}
        if name == "missing":
            raise remote.MoveError("unavailable")

    monkeypatch.setattr(remote, "preflight", ready)
    service = SimpleNamespace(all=lambda: list(machines.values()), check=check, get=machines.get)
    commands = {"runner": "agent"}
    assert await placement.pick_live(placement.PlacementSettings(), service, commands) is None
    assert not checked and not tried
    settings = placement.PlacementSettings(enabled=True, local_weight=0)
    assert await placement.pick_live(settings, service, commands) == "good"
    assert set(checked) == {"future", "stale"}
    assert set(tried) == {"missing", "less", "good"}
    assert placement.capacity(2, 8, 0.1, 20) > placement.capacity(1, 8, 0.1, 20)


async def test_live_pick_with_no_computer_to_rank_answers_this_pc_without_measuring_it(
    monkeypatch,
):
    """Sampling this PC's load takes a tenth of a second and could change nothing."""
    from types import SimpleNamespace

    measured: list[int] = []
    monkeypatch.setattr(placement, "_local_capacity", lambda weight: measured.append(weight) or 1.0)
    service = SimpleNamespace(all=lambda: [_machine("off", weight=0)], check=None, get=None)
    settings = placement.PlacementSettings(enabled=True, local_weight=2)

    assert await placement.pick_live(settings, service, {"runner": "agent"}) is None
    assert measured == []


@pytest.mark.skipif(not shutil.which("tmux"), reason="needs a real tmux")
@pytest.mark.parametrize("shared_again", [False, True])
def test_unsharing_takes_the_login_out_of_a_running_tmux_server(
    tmp_path: Path, shared_again: bool
) -> None:
    """A tmux server started by an older launcher holds the login for every later pane."""
    env_file = tmp_path / remote_os.GITHUB_ENV_FILE
    env_file.parent.mkdir(parents=True)
    env_file.write_text(github_access.env_file_body(TOKEN), encoding="utf-8")
    env = {
        "HOME": str(tmp_path),
        "PATH": os.environ["PATH"],
        "TERM": "xterm",
        "TMUX_TMPDIR": tempfile.mkdtemp(dir="/tmp"),  # noqa: S108 - a socket path must be short
    }

    def run(*argv: str, **more: str) -> str:
        done = subprocess.run(  # noqa: S603 — a private tmux in a temp folder
            argv, env={**env, **more}, capture_output=True, text=True, check=False, timeout=30
        )
        return done.stdout

    try:
        tokens = {"GH_TOKEN": TOKEN, "GITHUB_TOKEN": "the person's own"}
        run("tmux", "new-session", "-d", "-s", "jv-x", "sleep 30", **tokens)
        assert TOKEN in run("tmux", "show-environment", "-g")
        if shared_again:  # with a newer login, in the order ``share`` does it
            run("sh", "-c", github_access.tmux_script())
            env_file.write_text(github_access.env_file_body("gho_newer"), encoding="utf-8")
        run("sh", "-c", github_access.helper_script(False))
        left = run("tmux", "show-environment", "-g")
        assert TOKEN not in left and "GITHUB_TOKEN=the person's own" in left
        assert not env_file.exists()
    finally:
        run("tmux", "kill-server")
        shutil.rmtree(env["TMUX_TMPDIR"], ignore_errors=True)


@pytest.mark.parametrize("what", ["github", "copy-login", "claude-token"])
def test_a_login_leaves_for_another_computer_on_the_persons_click_only(
    monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    moved: list[str] = []

    async def move(computer_id: str, *_args: object) -> None:
        moved.append(computer_id)
        raise ComputerError("stop here", status=418)

    monkeypatch.setattr(github_access, "share", move)
    monkeypatch.setattr(computers_routes.toolbox, "copy_login", move)
    monkeypatch.setattr(computers_routes.toolbox, "save_claude_token", move)
    app = FastAPI()
    app.include_router(computers_routes.router)
    app.add_middleware(caller_gate)
    client = TestClient(app)
    person = dict(client.cookies)
    client.cookies.clear()  # the suite signs every TestClient in as the person
    url, body = f"/api/computers/c1/{what}", {"agent": "codex", "token": "made-up " * 8}
    assert client.post(url, json=body).status_code == 403
    assert client.post(url, json=body, headers={"Authorization": "Bearer k"}).status_code == 403
    assert moved == []
    assert client.post(url, json=body, headers={"Sec-Fetch-Site": "same-origin"}).status_code == 418
    client.cookies.update(person)
    assert client.post(url, json=body).status_code == 418
    assert moved == ["c1", "c1"]
